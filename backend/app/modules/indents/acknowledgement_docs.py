"""Acknowledgements as approved documents (2026-12-08).

A receipt used to be a single press that made everything true at once — received
quantities, the receiving point's stock, the issue and transport legs settled, returns
raised for what was turned away. Nobody checked the count before it moved stock.

Now the press SUBMITS an `ind_acknowledgements` row, and the life is:

    PENDING_APPROVAL ──every rung signs──▶ APPROVED ──submitter confirms──▶ CONFIRMED
          │  ▲                                  │
          │  └── resubmit ◀── RETURNED_FOR_CORRECTION (an approver sent it back)
          ├── an approver rejects ──▶ REJECTED   (nothing applied; submit again)
          └── the submitter withdraws ──▶ WITHDRAWN (nothing applied; submit again)

Rules that fail SILENTLY if narrowed:

  * NOTHING is applied before CONFIRMED. `apply_receipt` is the only writer, and it
    runs once, on the confirm press (or at submit where no ladder is configured).
  * ONE open acknowledgement per indent (`OPEN_ACK_STATUSES`), checked under a lock
    on the indent row. That is what stops the same goods being claimed twice while
    the first claim is still climbing, and the screen hides Acknowledge for the same
    reason.
  * An approver signs the receiver's own words: there is no route that edits a line.
  * No ladder configured for the project → applied on submit, exactly as before this
    existed. Calling the engine unconditionally would climb the reporting line and put
    every delivery in the company into a manager's queue on the day this deploys —
    the same reasoning `logistics.transport.dispatch_consignment` gives.
  * A ladder that resolves to nobody (every rung off, or the submitter at the top)
    leaves nobody to sign and nothing to confirm, so it is applied at once too.
"""
from __future__ import annotations

from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFoundError, PermissionError_, ValidationError
from app.modules.indents.enums import (
    OPEN_ACK_STATUSES, AckDocStatus, ApprovalAction, AuditAction, DocType, InstanceStatus,
)
from app.modules.indents.models import Indent, IndentAcknowledgement, IndentAcknowledgementItem
from app.platform.notifications import service as notifications
from app.platform.settings import attachments
from app.platform.settings.service import write_audit
from app.platform.workflow import engine, ladder
from app.platform.workflow.models import Action, Instance, Pending
from app.shared.models.base import utcnow
from app.shared.numbering import next_number

DOC_TYPE = DocType.INDENT_ACKNOWLEDGEMENT.value
SERIES = "indent_acknowledgement"
AUDIT_ENTITY = "ind_acknowledgements"

ALREADY_OPEN = ("{no} is already {state} for this delivery. Wait for it to finish, or "
                "withdraw it and submit again.")
_STATE_WORDS = {
    AckDocStatus.PENDING_APPROVAL.value: "waiting for approval",
    AckDocStatus.RETURNED_FOR_CORRECTION.value: "returned to you for correction",
    AckDocStatus.APPROVED.value: "approved and waiting for you to confirm",
}


def _d(value) -> Decimal:
    return Decimal(str(value or 0))


def _context(ack: IndentAcknowledgement, indent: Indent) -> dict:
    return {
        "doc_no": ack.ack_no,
        "doc_summary": f"Acknowledgement {ack.ack_no} for {indent.indent_no}",
        "project_id": indent.project_id,
        "department_id": indent.department_id,
        "requester_position_id": ack.submitted_position_id,
        "requester_position_name": ack.submitted_position_name,
        "total_quantity": float(ack.accepted_qty or 0),
    }


def _payload(ack: IndentAcknowledgement):
    """The receiver's statement, back in the shape `apply_receipt` takes."""
    lines: dict[int, Decimal] = {}
    rejections: dict[int, list[dict]] = {}
    packages: dict[int, dict] = {}
    for item in ack.items:
        lines[int(item.indent_item_id)] = _d(item.received_qty)
        if item.rejections:
            rejections[int(item.indent_item_id)] = list(item.rejections)
        if item.package_receipts:
            packages[int(item.indent_item_id)] = dict(item.package_receipts)
    return lines, rejections, packages


async def open_for_indents(db: AsyncSession, indent_ids) -> dict[int, IndentAcknowledgement]:
    """The open acknowledgement of each indent, if any. ONE query for a whole list."""
    ids = [int(i) for i in indent_ids or []]
    if not ids:
        return {}
    rows = (await db.execute(
        select(IndentAcknowledgement)
        .where(IndentAcknowledgement.indent_id.in_(ids),
               IndentAcknowledgement.status.in_(OPEN_ACK_STATUSES))
        .order_by(IndentAcknowledgement.id.desc())
    )).scalars().all()
    out: dict[int, IndentAcknowledgement] = {}
    for row in rows:
        out.setdefault(int(row.indent_id), row)
    return out


def summary(ack: IndentAcknowledgement, user) -> dict:
    """A row for lists and banners, with what THIS login may do to it."""
    mine = ack.submitted_by_id == getattr(user, "id", None)
    status = ack.status
    return {
        **{c: getattr(ack, c) for c in (
            "id", "ack_no", "indent_id", "indent_no", "status", "total_lines",
            "submitted_by_id", "submitted_by_name", "submitted_position_name",
            "current_stage_name", "current_approver_name", "approved_at",
            "decided_by_name", "decision_comments", "confirmed_at", "confirmed_by_name",
            "created_at")},
        "accepted_qty": float(ack.accepted_qty or 0),
        "rejected_qty": float(ack.rejected_qty or 0),
        "can_confirm": mine and status == AckDocStatus.APPROVED.value,
        "can_withdraw": mine and status in OPEN_ACK_STATUSES,
        "can_resubmit": mine and status == AckDocStatus.RETURNED_FOR_CORRECTION.value,
    }


async def _lock_indent(db: AsyncSession, indent_id: int) -> None:
    """Serialise acknowledgements of one indent: two presses at once must not both see
    "nothing open" and both submit."""
    await db.execute(select(Indent.id).where(Indent.id == indent_id).with_for_update())


async def _refresh_approver(db: AsyncSession, ack: IndentAcknowledgement) -> None:
    ack.current_approver_name = await engine.current_approver_label(db, DOC_TYPE, ack.id)
    instance = await _instance(db, ack.id)
    ack.current_stage_name = getattr(instance, "current_stage_name", None)


async def _instance(db: AsyncSession, ack_id: int) -> Instance | None:
    return (await db.execute(
        select(Instance).where(Instance.doc_type == DOC_TYPE, Instance.doc_id == ack_id)
        .order_by(Instance.id.desc()).limit(1)
    )).scalars().first()


async def _apply(db: AsyncSession, ack: IndentAcknowledgement, indent: Indent, user) -> list[dict]:
    from app.modules.indents import service as indent_service

    lines, rejections, packages = _payload(ack)
    returns = await indent_service.apply_receipt(
        db, indent, lines, user, condition=ack.condition, remarks=ack.remarks,
        package_receipts=packages, rejections=rejections, ack_no=ack.ack_no)
    ack.status = AckDocStatus.CONFIRMED.value
    ack.confirmed_at = utcnow()
    ack.confirmed_by_name = getattr(user, "full_name", None)
    ack.current_approver_name = None
    ack.current_stage_name = None
    return returns


async def submit(db: AsyncSession, indent: Indent, lines: dict[int, Decimal], user, *,
                 condition: str | None, remarks: str | None,
                 package_receipts: dict[int, dict], rejections: dict[int, list[dict]]):
    """Save the receiver's statement and start it on its ladder (or apply it, if none)."""
    from app.modules.indents import service as indent_service

    await _lock_indent(db, indent.id)
    existing = (await open_for_indents(db, [indent.id])).get(indent.id)
    if existing is not None:
        raise ValidationError(ALREADY_OPEN.format(
            no=existing.ack_no, state=_STATE_WORDS.get(existing.status, "open")))
    await indent_service.check_receipt(db, indent, lines, rejections)
    # The packages named must be the line's own; checked now, not at confirmation.
    await indent_service._package_receipt_notes(db, indent, package_receipts or {})

    by_id = {item.id: item for item in indent.items}
    rejections = {k: v for k, v in (rejections or {}).items() if v}
    position_id = getattr(user, "active_position_id", None)
    position_name = None
    if position_id is not None:
        from app.platform.hcm.models import HcmPosition
        position = await db.get(HcmPosition, position_id)
        position_name = position.name if position else None

    ack = IndentAcknowledgement(
        ack_no=await next_number(db, SERIES, project=getattr(indent, "project_name", None)),
        indent_id=indent.id,
        indent_no=indent.indent_no,
        status=AckDocStatus.PENDING_APPROVAL.value,
        condition=condition,
        remarks=(remarks or "").strip() or None,
        submitted_by_id=user.id,
        submitted_by_name=getattr(user, "full_name", None),
        submitted_position_id=position_id,
        submitted_position_name=position_name,
        project_id=getattr(indent, "project_id", None),
        project_name=getattr(indent, "project_name", None),
    )
    accepted = rejected = Decimal("0")
    for line_id, quantity in lines.items():
        item = by_id[line_id]
        refused = sum((_d(r.get("quantity")) for r in rejections.get(line_id, [])),
                      Decimal("0"))
        accepted += _d(quantity)
        rejected += refused
        ack.items.append(IndentAcknowledgementItem(
            indent_item_id=line_id, item_code=getattr(item, "item_code", None),
            item_name=getattr(item, "item_name", None),
            uom_code=getattr(item, "uom_code", None), received_qty=_d(quantity), rejected_qty=refused,
            rejections=rejections.get(line_id) or None,
            package_receipts=(package_receipts or {}).get(line_id) or None,
        ))
    ack.total_lines = len(ack.items)
    ack.accepted_qty = accepted
    ack.rejected_qty = rejected
    db.add(ack)
    await db.flush()

    raiser_role_id = await ladder.role_of_position(db, position_id)
    configured = await ladder.find_ladder(
        db, getattr(indent, "project_id", None), DOC_TYPE, raiser_role_id)
    returns: list[dict] = []
    if configured is None:
        # Decision 7: nothing configured → applied now, as before this existed.
        returns = await _apply(db, ack, indent, user)
        summary_text = "Acknowledged (no approval configured for this project)"
    else:
        instance = await engine.start(db, DOC_TYPE, ack.id, _context(ack, indent), user)
        if instance.status == InstanceStatus.APPROVED.value:
            # Nobody left to sign (every rung off, or the submitter at the top): there is
            # no decision to confirm, so it is applied now.
            returns = await _apply(db, ack, indent, user)
            summary_text = "Acknowledged (the ladder needed no further signature)"
        else:
            await _refresh_approver(db, ack)
            summary_text = f"Submitted for approval — with {ack.current_approver_name or 'the approver'}"

    await write_audit(
        db, entity=AUDIT_ENTITY, entity_id=ack.id, entity_no=ack.ack_no,
        action=AuditAction.CREATE, actor=user,
        after={"indent": indent.indent_no, "status": ack.status,
               "accepted": float(accepted), "rejected": float(rejected)},
        summary=summary_text,
    )
    await db.commit()
    await db.refresh(indent)
    await db.refresh(ack)
    out = await indent_service._attach_capabilities(db, indent, user)
    out.receipt_returns = returns
    out.acknowledgement = summary(ack, user)
    return out


async def _load(db: AsyncSession, ack_id: int, *, lock: bool = False) -> IndentAcknowledgement:
    stmt = select(IndentAcknowledgement).where(IndentAcknowledgement.id == ack_id)
    if lock:
        stmt = stmt.with_for_update()
    ack = (await db.execute(stmt)).scalars().first()
    if ack is None:
        raise NotFoundError(f"Acknowledgement {ack_id} not found")
    return ack


async def _indent_of(db: AsyncSession, ack: IndentAcknowledgement) -> Indent:
    from app.modules.indents import service as indent_service

    return await indent_service.get_indent(db, ack.indent_id)


async def _is_party(db: AsyncSession, ack: IndentAcknowledgement, user) -> bool:
    """Waiting on this login, or carrying a decision they took."""
    instance = await _instance(db, ack.id)
    if instance is None:
        return False
    pending = await db.scalar(select(func.count()).select_from(Pending).where(
        Pending.instance_id == instance.id, Pending.approver_id == user.id))
    if pending:
        return True
    acted = await db.scalar(select(func.count()).select_from(Action).where(
        Action.instance_id == instance.id, Action.actor_id == user.id))
    return bool(acted)


async def _assert_can_view(db: AsyncSession, ack: IndentAcknowledgement, indent: Indent,
                           user) -> None:
    from app.modules.indents import service as indent_service

    if ack.submitted_by_id == user.id:
        return
    if await indent_service.can_receive(db, indent, user):
        return
    if await _is_party(db, ack, user):
        return
    if await engine.is_workflow_admin(db, user):
        return
    raise NotFoundError(f"Acknowledgement {ack.id} not found")


async def _ladder(db: AsyncSession, ack: IndentAcknowledgement,
                  history: list[Action]) -> list[dict]:
    """The frozen chain, each rung marked with how far it has got."""
    instance = await _instance(db, ack.id)
    chain = [link for link in (getattr(instance, "resolved_chain", None) or [])
             if isinstance(link, dict)]
    last_by_sequence: dict[int, Action] = {}
    for action in history:
        if action.stage_sequence is not None and action.action != ApprovalAction.SUBMITTED.value:
            last_by_sequence[int(action.stage_sequence)] = action
    current = getattr(instance, "current_sequence", None)
    in_progress = getattr(instance, "status", None) == InstanceStatus.IN_PROGRESS.value
    steps = []
    for link in chain:
        sequence = int(link.get("sequence") or 0)
        acted = last_by_sequence.get(sequence)
        if acted is not None and acted.action == ApprovalAction.APPROVED.value:
            state = "done"
        elif acted is not None and acted.action == ApprovalAction.SKIPPED.value:
            state = "skipped"
        elif acted is not None and acted.action == ApprovalAction.REJECTED.value:
            state = "rejected"
        elif acted is not None and acted.action == ApprovalAction.RETURNED.value and \
                ack.status == AckDocStatus.RETURNED_FOR_CORRECTION.value:
            state = "returned"
        elif in_progress and sequence == current:
            state = "current"
        else:
            state = "upcoming"
        steps.append({
            "sequence": sequence,
            "stage_name": link.get("role_name") or link.get("stage_name"),
            "approver_names": [n for n in (link.get("approver_names") or []) if n],
            "state": state,
            "actor_name": acted.actor_name if acted is not None else None,
            "acted_at": acted.acted_at if acted is not None else None,
            "comments": acted.comments if acted is not None else None,
        })
    return steps


async def detail(db: AsyncSession, ack_id: int, user) -> dict:
    from app.modules.indents import service as indent_service

    ack = await _load(db, ack_id)
    indent = await _indent_of(db, ack)
    await _assert_can_view(db, ack, indent, user)
    history = list(await engine.history(db, DOC_TYPE, ack.id))
    turn = (ack.status == AckDocStatus.PENDING_APPROVAL.value
            and ack.submitted_by_id != user.id
            and await engine.can_act_now(db, DOC_TYPE, ack.id, user))
    by_line = {item.id: item for item in indent.items}
    # "Received before" means before THIS document: once it (or a later one) has been
    # confirmed, the line's live figure already includes it and would count it twice.
    since: dict[int, Decimal] = {}
    # One open per indent at a time, so id order IS confirmation order (a timestamp
    # loses its microseconds in MySQL and would miss this very document).
    if ack.status == AckDocStatus.CONFIRMED.value:
        rows = await db.execute(
            select(IndentAcknowledgementItem.indent_item_id,
                   func.sum(IndentAcknowledgementItem.received_qty))
            .join(IndentAcknowledgement,
                  IndentAcknowledgement.id == IndentAcknowledgementItem.acknowledgement_id)
            .where(IndentAcknowledgement.indent_id == ack.indent_id,
                   IndentAcknowledgement.status == AckDocStatus.CONFIRMED.value,
                   IndentAcknowledgement.id >= ack.id)
            .group_by(IndentAcknowledgementItem.indent_item_id))
        since = {int(line_id): Decimal(total or 0) for line_id, total in rows.all()}
    items = []
    for item in ack.items:
        line = by_line.get(int(item.indent_item_id))
        items.append({
            "id": item.id, "indent_item_id": item.indent_item_id,
            "item_code": item.item_code, "item_name": item.item_name,
            "uom_code": item.uom_code,
            "received_qty": float(item.received_qty or 0),
            "rejected_qty": float(item.rejected_qty or 0),
            "rejections": item.rejections, "package_receipts": item.package_receipts,
            "approved_quantity": float(indent_service.owed_quantity(line)) if line else None,
            "already_received": float(max(
                Decimal(line.received_quantity or 0) - since.get(int(item.indent_item_id), Decimal(0)),
                Decimal(0))) if line else None,
        })
    photos = await attachments.list_attachments(
        db, indent_service.ACK_ENTITY_TYPE, indent.id)
    point = await indent_service.str_destination_point(db, indent)
    point_name = None
    if point:
        from app.shared.models.warehouse import Warehouse
        row = await db.get(Warehouse, point)
        point_name = row.name if row else None
    return {
        **summary(ack, user),
        "condition": ack.condition,
        "remarks": ack.remarks,
        "project_name": ack.project_name,
        "indent_type": indent.indent_type,
        "indent_status": indent.status,
        "requested_by_name": indent.requested_by_name,
        "raised_for_position_name": indent.raised_for_position_name,
        "raised_for_employee_name": indent.raised_for_employee_name,
        "delivery_point_name": point_name,
        "items": items,
        "ladder": await _ladder(db, ack, history),
        "history": [{
            "stage_name": a.stage_name, "actor_name": a.actor_name,
            "actor_position": a.actor_position, "action": a.action,
            "comments": a.comments, "acted_at": a.acted_at,
        } for a in history],
        "photo_count": sum(1 for p in photos
                           if indent_service.ack_category_base(p.doc_category)
                           == indent_service.ACK_PHOTO_CATEGORY),
        "can_approve": bool(turn),
        "can_reject": bool(turn),
        "can_return": bool(turn),
    }


async def for_indent(db: AsyncSession, indent_id: int, user) -> list[dict]:
    """Every acknowledgement of one indent, newest first — its receipt history."""
    from app.modules.indents import service as indent_service

    indent = await indent_service.get_indent(db, indent_id)
    if not (await indent_service.can_receive(db, indent, user)):
        # Anyone who may read the indent may read its receipts.
        await indent_service.get_indent(db, indent_id, user)
    rows = (await db.execute(
        select(IndentAcknowledgement).where(IndentAcknowledgement.indent_id == indent_id)
        .order_by(IndentAcknowledgement.id.desc())
    )).scalars().all()
    return [summary(row, user) for row in rows]


async def _notify_submitter(db: AsyncSession, ack: IndentAcknowledgement, title: str,
                            body: str) -> None:
    await notifications.notify(
        db, [ack.submitted_by_id], title=title, body=body,
        deep_link=f"/indents/acknowledgements/{ack.indent_id}",
        entity_type="INDENT_ACKNOWLEDGEMENT", entity_id=ack.id)


async def act(db: AsyncSession, ack_id: int, action: ApprovalAction, comments: str | None,
              user) -> dict:
    """Approve, reject or return. The engine owns the chain; this owns the status."""
    ack = await _load(db, ack_id, lock=True)
    indent = await _indent_of(db, ack)
    if ack.status != AckDocStatus.PENDING_APPROVAL.value:
        raise ValidationError(
            f"{ack.ack_no} is not waiting for approval (status {ack.status})")
    if ack.submitted_by_id == user.id:
        raise ValidationError("You cannot approve or reject your own acknowledgement")
    comments = (comments or "").strip()
    if action in (ApprovalAction.REJECTED, ApprovalAction.RETURNED) and not comments:
        raise ValidationError("Say why, so the receiver knows what to put right")

    context = _context(ack, indent)
    if action == ApprovalAction.RETURNED:
        # Always straight back to the receiver: they are the only one who can retake a
        # photo or recount. A rung in between has nothing of theirs to correct.
        await engine.return_for_correction(db, DOC_TYPE, ack.id, user, comments,
                                           context=context, target_sequence=0)
        ack.status = AckDocStatus.RETURNED_FOR_CORRECTION.value
        ack.current_approver_name = ack.submitted_by_name
        ack.decided_by_name = getattr(user, "full_name", None)
        ack.decision_comments = comments
        await _notify_submitter(
            db, ack, f"{ack.ack_no} returned to you",
            f"{ack.decided_by_name} returned your acknowledgement of {ack.indent_no}: "
            f"{comments}")
    else:
        instance = await engine.act(db, DOC_TYPE, ack.id, action.value, user, comments,
                                    context=context)
        ack.decided_by_name = getattr(user, "full_name", None)
        ack.decision_comments = comments or None
        if instance.status == InstanceStatus.APPROVED.value:
            ack.status = AckDocStatus.APPROVED.value
            ack.approved_at = utcnow()
            ack.current_approver_name = ack.submitted_by_name
            ack.current_stage_name = None
            await _notify_submitter(
                db, ack, f"{ack.ack_no} approved — confirm it",
                f"Every approver has signed your acknowledgement of {ack.indent_no}. "
                "Open it and press Confirm acknowledgement to receive the goods into stock.")
        elif instance.status == InstanceStatus.REJECTED.value:
            ack.status = AckDocStatus.REJECTED.value
            ack.current_approver_name = None
            ack.current_stage_name = None
            await _notify_submitter(
                db, ack, f"{ack.ack_no} rejected",
                f"{ack.decided_by_name} rejected your acknowledgement of {ack.indent_no}: "
                f"{comments}. Nothing was received; count again and submit a new one.")
        else:
            await _refresh_approver(db, ack)

    await write_audit(
        db, entity=AUDIT_ENTITY, entity_id=ack.id, entity_no=ack.ack_no,
        action=AuditAction.UPDATE, actor=user,
        before={"status": AckDocStatus.PENDING_APPROVAL.value},
        after={"status": ack.status, **({"comments": comments} if comments else {})},
        summary=f"{action.value.title()} acknowledgement",
    )
    await db.commit()
    return await detail(db, ack.id, user)


def _assert_submitter(ack: IndentAcknowledgement, user, verb: str) -> None:
    if ack.submitted_by_id != user.id:
        raise PermissionError_(
            f"Only {ack.submitted_by_name or 'the person who submitted it'} can {verb} "
            f"{ack.ack_no}")


async def confirm(db: AsyncSession, ack_id: int, user) -> dict:
    """The submitter's last press: every rung has signed, now make it true."""
    ack = await _load(db, ack_id, lock=True)
    _assert_submitter(ack, user, "confirm")
    if ack.status != AckDocStatus.APPROVED.value:
        raise ValidationError(
            f"{ack.ack_no} can be confirmed once it is approved (status {ack.status})")
    indent = await _indent_of(db, ack)
    await _lock_indent(db, indent.id)
    returns = await _apply(db, ack, indent, user)
    await write_audit(
        db, entity=AUDIT_ENTITY, entity_id=ack.id, entity_no=ack.ack_no,
        action=AuditAction.UPDATE, actor=user,
        before={"status": AckDocStatus.APPROVED.value},
        after={"status": ack.status,
               **({"returns": ", ".join(r.get("return_no", "") for r in returns)}
                  if returns else {})},
        summary="Confirmed acknowledgement — goods received into stock",
    )
    await db.commit()
    out = await detail(db, ack.id, user)
    out["receipt_returns"] = returns
    return out


async def withdraw(db: AsyncSession, ack_id: int, comments: str | None, user) -> dict:
    """Take an open acknowledgement back — nothing was applied, so nothing is undone."""
    ack = await _load(db, ack_id, lock=True)
    _assert_submitter(ack, user, "withdraw")
    if ack.status not in OPEN_ACK_STATUSES:
        raise ValidationError(f"{ack.ack_no} is no longer open (status {ack.status})")
    before = ack.status
    await engine.abandon(db, DOC_TYPE, ack.id, user,
                         (comments or "").strip() or "Withdrawn by the receiver")
    ack.status = AckDocStatus.WITHDRAWN.value
    ack.current_approver_name = None
    ack.current_stage_name = None
    await write_audit(
        db, entity=AUDIT_ENTITY, entity_id=ack.id, entity_no=ack.ack_no,
        action=AuditAction.UPDATE, actor=user, before={"status": before},
        after={"status": ack.status}, summary="Withdrew acknowledgement")
    await db.commit()
    return await detail(db, ack.id, user)


async def resubmit(db: AsyncSession, ack_id: int, user) -> dict:
    """Back up the ladder after a return — at the rung that sent it back. The photos
    may have been retaken; the counts are the same statement, re-checked."""
    from app.modules.indents import service as indent_service

    ack = await _load(db, ack_id, lock=True)
    _assert_submitter(ack, user, "resubmit")
    if ack.status != AckDocStatus.RETURNED_FOR_CORRECTION.value:
        raise ValidationError(
            f"{ack.ack_no} was not returned for correction (status {ack.status})")
    indent = await _indent_of(db, ack)
    lines, rejections, _packages = _payload(ack)
    await indent_service.check_receipt(db, indent, lines, rejections)
    await engine.resubmit_correction(db, DOC_TYPE, ack.id, user, context=_context(ack, indent))
    ack.status = AckDocStatus.PENDING_APPROVAL.value
    await _refresh_approver(db, ack)
    await write_audit(
        db, entity=AUDIT_ENTITY, entity_id=ack.id, entity_no=ack.ack_no,
        action=AuditAction.UPDATE, actor=user,
        before={"status": AckDocStatus.RETURNED_FOR_CORRECTION.value},
        after={"status": ack.status}, summary="Resubmitted acknowledgement")
    await db.commit()
    return await detail(db, ack.id, user)


async def photos(db: AsyncSession, ack_id: int, user):
    """The delivery proof an approver signs against, behind the acknowledgement's own
    gate — an approver need not be able to read the indent to see its photos."""
    from app.modules.indents import service as indent_service

    ack = await _load(db, ack_id)
    indent = await _indent_of(db, ack)
    await _assert_can_view(db, ack, indent, user)
    return await attachments.list_attachments(db, indent_service.ACK_ENTITY_TYPE, indent.id)


async def photo_file(db: AsyncSession, ack_id: int, attachment_id: int, user):
    from app.modules.indents import service as indent_service

    ack = await _load(db, ack_id)
    indent = await _indent_of(db, ack)
    await _assert_can_view(db, ack, indent, user)
    row = await attachments.require_attachment(
        db, attachment_id, entity_type=indent_service.ACK_ENTITY_TYPE)
    if int(row.entity_id) != int(indent.id):
        raise NotFoundError(f"Attachment {attachment_id} not found")
    return row


async def assert_proof_editable(db: AsyncSession, indent_id: int) -> None:
    """Delivery photos are the evidence the approvers sign against: frozen while an
    acknowledgement is waiting or approved, open again once it is returned (that is
    when a photo is retaken) or ended."""
    ack = (await open_for_indents(db, [indent_id])).get(int(indent_id))
    if ack is not None and ack.status in (AckDocStatus.PENDING_APPROVAL.value,
                                          AckDocStatus.APPROVED.value):
        raise ValidationError(
            f"The photos are part of {ack.ack_no}, which is "
            f"{_STATE_WORDS.get(ack.status, 'open')}. They can be changed if it is "
            "returned to you, or after you withdraw it.")
