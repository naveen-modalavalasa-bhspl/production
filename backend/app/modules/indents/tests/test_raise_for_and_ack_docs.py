"""Raise an indent FOR a reporting position, and acknowledgements that are approved
before they count (2026-12-08). DB-backed, on the real engine and ladder.

The org (one project, every post held unless said otherwise):

    RM (603) ─ DM (604) ─┬─ OE (605) ─┬─ Pilot (606)        held by "Pilot"
                         │            └─ Pilot (607)        VACANT
                         └─ OE-B (608)
    RM-2 (613) ─ DM-2 (614)                                  another branch

What these pin:

  * the picker offers the raiser and every ACTIVE post under them, nearest first,
    vacant ones marked — and nothing without `indent.create_for_reportee`;
  * a post outside the tree, a raiser without the permission and an STR are refused;
  * an indent raised for a post IS that post's: position, project, ladder — while the
    raiser stays the requester and both of them can read it;
  * receipt: the holder and the raiser may sign; a vacant post leaves the raiser alone;
  * an acknowledgement climbs its ladder and changes NOTHING until every rung has
    signed and the submitter confirms; one open at a time; reject / return / withdraw
    apply nothing; no ladder configured applies at once.
"""
from datetime import date
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.core.exceptions import PermissionError_, ValidationError
from app.modules.indents import acknowledgement_docs, raise_for, service
from app.modules.indents.enums import AckDocStatus, ApprovalAction, IndentType
from app.modules.indents.models import Indent, IndentAcknowledgement, IndentItem
from app.modules.indents.schemas import IndentCreate, IndentItemIn
from app.platform.hcm.models import HcmEmployee, HcmPosition, HcmPositionAssignment
from app.platform.workflow import ladder_config
from app.platform.workflow.schemas import LadderIn
from app.shared.enums import DocType, IndentStatus
from app.shared.models.base import utcnow
from app.shared.models.master import Item

pytestmark = pytest.mark.asyncio

PROJECT, PROJECT_NAME = 700, "AP-104"
RANKS = {3: "Regional Manager", 4: "District Manager", 5: "OE", 6: "Pilot"}
# position -> (name, rank, parent, held?)
POSTS = {
    603: ("RM", 3, None, True), 604: ("DM Anantapur", 4, 603, True),
    605: ("OE Kadiri", 5, 604, True), 606: ("LIP Badangi", 6, 605, True),
    607: ("LIP Mudigubba", 6, 605, False), 608: ("OE Dharmavaram", 5, 604, True),
    613: ("RM-2", 3, None, True), 614: ("DM Kurnool", 4, 613, True),
}


async def _org(db) -> dict[int, HcmEmployee]:
    for pid, (name, rank, parent, _held) in POSTS.items():
        db.add(HcmPosition(id=pid, name=name, role_id=rank, role_name=RANKS[rank],
                           parent_position_id=parent, is_active=True, synced_at=utcnow()))
    await db.flush()
    people = {}
    for pid, (name, _rank, _parent, held) in POSTS.items():
        if not held:
            continue
        person = HcmEmployee(id=pid, full_name=f"{name} holder", emp_code=f"E{pid}",
                             project_id=PROJECT, project_name=PROJECT_NAME,
                             is_active=True, synced_at=utcnow())
        db.add(person)
        await db.flush()
        db.add(HcmPositionAssignment(id=pid, employee_id=pid, position_id=pid,
                                     is_active=True, is_primary=True, synced_at=utcnow()))
        person.active_position_id = pid
        people[pid] = person
    await db.commit()
    return people


def _due() -> date:
    from datetime import timedelta
    return date.today() + timedelta(days=7)


def _allow(monkeypatch, allowed: bool = True) -> None:
    monkeypatch.setattr(raise_for, "may_raise_for_others", AsyncMock(return_value=allowed))


async def _item(db) -> Item:
    item = Item(code="GLV-1", name="Gloves", uom_code="BOX")
    db.add(item)
    await db.commit()
    return item


# --------------------------------------------------------------------------- #
#  Change 1 — raising for a reporting position
# --------------------------------------------------------------------------- #

async def test_the_picker_offers_myself_then_my_whole_tree(db, monkeypatch):
    people = await _org(db)
    _allow(monkeypatch)

    out = await raise_for.options(db, people[604])

    ids = [row["position_id"] for row in out["items"]]
    assert ids[0] == 604 and out["items"][0]["is_self"]
    assert set(ids) == {604, 605, 606, 607, 608}          # never the other branch
    depths = {row["position_id"]: row["depth"] for row in out["items"]}
    assert depths[605] == 1 and depths[606] == 2
    vacant = next(row for row in out["items"] if row["position_id"] == 607)
    assert vacant["is_vacant"] and vacant["holder_name"] is None
    assert vacant["reports_to_position_name"] == "OE Kadiri"


async def test_without_the_permission_the_picker_offers_only_myself(db, monkeypatch):
    people = await _org(db)
    _allow(monkeypatch, False)

    out = await raise_for.options(db, people[604])

    assert not out["can_raise_for_others"]
    assert [row["position_id"] for row in out["items"]] == [604]


async def test_outside_the_tree_without_permission_and_an_str_are_refused(db, monkeypatch):
    people = await _org(db)
    _allow(monkeypatch)
    with pytest.raises(PermissionError_):
        await raise_for.resolve(db, people[604], 614)              # another branch
    with pytest.raises(PermissionError_):
        await raise_for.resolve(db, people[605], 608)              # a peer, not a report
    with pytest.raises(ValidationError):
        await raise_for.resolve(db, people[604], 606, indent_type=IndentType.STR.value)
    _allow(monkeypatch, False)
    with pytest.raises(PermissionError_):
        await raise_for.resolve(db, people[604], 606)
    # Raising for yourself never needs the permission.
    assert await raise_for.resolve(db, people[604], 604) is None


async def test_an_indent_raised_for_a_report_is_that_posts_indent(db, monkeypatch):
    people = await _org(db)
    _allow(monkeypatch)
    item = await _item(db)

    indent = await service.create_indent(db, IndentCreate(
        raised_for_position_id=606, required_date=_due(),
        items=[IndentItemIn(item_id=item.id, quantity=50)]), people[604])

    assert indent.position_id == 606 and indent.position_name == "LIP Badangi"
    assert indent.requested_by_id == 604                     # the raiser is accountable
    assert indent.raised_for_position_id == 606
    assert indent.raised_for_employee_id == 606
    assert indent.raised_by_position_id == 604
    assert indent.project_id == PROJECT
    # Both of them can open it; a peer cannot.
    db.info.clear()
    assert (await service._assert_can_view_indent(db, indent.id, people[604])).id == indent.id
    db.info.clear()
    assert (await service._assert_can_view_indent(db, indent.id, people[606])).id == indent.id


async def test_a_vacant_post_is_received_by_the_raiser_alone(db, monkeypatch):
    people = await _org(db)
    _allow(monkeypatch)
    item = await _item(db)
    held = await service.create_indent(db, IndentCreate(
        raised_for_position_id=606, required_date=_due(),
        items=[IndentItemIn(item_id=item.id, quantity=5)]), people[604])
    vacant = await service.create_indent(db, IndentCreate(
        raised_for_position_id=607, required_date=_due(),
        items=[IndentItemIn(item_id=item.id, quantity=5)]), people[604])

    assert vacant.raised_for_employee_id is None
    # Held: the holder and the raiser. Never somebody in between.
    assert await service.can_receive(db, held, people[606])
    assert await service.can_receive(db, held, people[604])
    assert not await service.can_receive(db, held, people[605])
    # Vacant: only the raiser.
    assert await service.can_receive(db, vacant, people[604])
    assert not await service.can_receive(db, vacant, people[605])


# --------------------------------------------------------------------------- #
#  Change 2 — the acknowledgement document
# --------------------------------------------------------------------------- #

async def _delivered_indent(db, people) -> tuple[Indent, IndentItem]:
    item = await _item(db)
    indent = Indent(indent_no="IND-T-1", indent_date=date.today(),
                    requested_by_id=606, requested_by_name="LIP Badangi holder",
                    position_id=606, project_id=PROJECT, project_name=PROJECT_NAME,
                    status=IndentStatus.ALLOCATED.value, total_items=1,
                    total_qty=Decimal("10"))
    db.add(indent)
    await db.flush()
    line = IndentItem(indent_id=indent.id, line_no=1, item_id=item.id, item_code=item.code,
                      item_name=item.name, uom_code="BOX", quantity=Decimal("10"),
                      approved_quantity=Decimal("10"))
    db.add(line)
    await db.commit()
    return indent, line


@pytest.fixture
def receipt(monkeypatch):
    """The receipt RULES and the receipt APPLICATION have their own tests
    (test_receipt_rejections, test_item_wise_receipt_photo). Here the question is only
    WHEN the application runs, so it is recorded rather than performed."""
    applied: list[dict] = []

    async def _apply(db, indent, lines, user, **kw):
        for line_id, qty in lines.items():
            row = next(i for i in indent.items if i.id == line_id)
            row.received_quantity = (row.received_quantity or 0) + qty
        applied.append({"by": user.id, "lines": dict(lines), "ack": kw.get("ack_no")})
        return []

    monkeypatch.setattr(service, "check_receipt", AsyncMock())
    monkeypatch.setattr(service, "_package_receipt_notes", AsyncMock(return_value=[]))
    monkeypatch.setattr(service, "apply_receipt", _apply)
    return applied


async def _ladder(db, people, *rungs):
    await ladder_config.save_ladder(db, LadderIn(
        project_id=PROJECT, doc_type=DocType.INDENT_ACKNOWLEDGEMENT.value,
        rungs=[{"position_role_id": rank, "name": RANKS[rank],
                "is_enabled": rank in rungs, "conditions": []} for rank in (3, 4, 5)],
    ), people[603])
    await db.commit()


async def test_no_ladder_applies_at_once_exactly_as_before(db, receipt):
    people = await _org(db)
    indent, line = await _delivered_indent(db, people)

    out = await service.acknowledge_receipt(db, indent.id, {line.id: Decimal("8")}, people[606])

    assert out.acknowledgement["status"] == AckDocStatus.CONFIRMED.value
    assert len(receipt) == 1


async def test_nothing_counts_until_every_rung_signs_and_the_submitter_confirms(db, receipt):
    people = await _org(db)
    await _ladder(db, people, 5, 4)                       # OE, then DM
    indent, line = await _delivered_indent(db, people)

    out = await service.acknowledge_receipt(db, indent.id, {line.id: Decimal("8")}, people[606])
    ack_id = out.acknowledgement["id"]
    assert out.acknowledgement["status"] == AckDocStatus.PENDING_APPROVAL.value
    assert receipt == []                                  # nothing received yet

    # One open acknowledgement at a time — the same goods cannot be claimed twice.
    with pytest.raises(ValidationError):
        await service.acknowledge_receipt(db, indent.id, {line.id: Decimal("2")}, people[606])
    # The submitter cannot sign their own.
    with pytest.raises(ValidationError):
        await acknowledgement_docs.act(db, ack_id, ApprovalAction.APPROVED, "", people[606])

    detail = await acknowledgement_docs.act(db, ack_id, ApprovalAction.APPROVED, "", people[605])
    assert detail["status"] == AckDocStatus.PENDING_APPROVAL.value
    assert [s["state"] for s in detail["ladder"]] == ["done", "current"]
    detail = await acknowledgement_docs.act(db, ack_id, ApprovalAction.APPROVED, "ok", people[604])
    assert detail["status"] == AckDocStatus.APPROVED.value
    assert detail["can_confirm"] is False                 # DM is not the submitter
    assert receipt == []                                  # approved is not received

    with pytest.raises(PermissionError_):
        await acknowledgement_docs.confirm(db, ack_id, people[604])
    done = await acknowledgement_docs.confirm(db, ack_id, people[606])
    assert done["status"] == AckDocStatus.CONFIRMED.value
    assert receipt == [{"by": 606, "lines": {line.id: Decimal("8")},
                        "ack": done["ack_no"]}]
    # "Received before" is before THIS document, so confirming it does not count it twice.
    assert [i["already_received"] for i in done["items"]] == [0.0]


async def test_a_rejection_applies_nothing_and_frees_the_indent(db, receipt):
    people = await _org(db)
    await _ladder(db, people, 5)
    indent, line = await _delivered_indent(db, people)
    out = await service.acknowledge_receipt(db, indent.id, {line.id: Decimal("8")}, people[606])

    with pytest.raises(ValidationError):                   # a reason is required
        await acknowledgement_docs.act(db, out.acknowledgement["id"],
                                       ApprovalAction.REJECTED, "", people[605])
    detail = await acknowledgement_docs.act(db, out.acknowledgement["id"],
                                            ApprovalAction.REJECTED, "Recount", people[605])
    assert detail["status"] == AckDocStatus.REJECTED.value
    assert receipt == []
    again = await service.acknowledge_receipt(db, indent.id, {line.id: Decimal("7")}, people[606])
    assert again.acknowledgement["status"] == AckDocStatus.PENDING_APPROVAL.value


async def test_a_return_goes_to_the_submitter_who_resubmits_or_withdraws(db, receipt):
    people = await _org(db)
    await _ladder(db, people, 5, 4)
    indent, line = await _delivered_indent(db, people)
    out = await service.acknowledge_receipt(db, indent.id, {line.id: Decimal("8")}, people[606])
    ack_id = out.acknowledgement["id"]

    detail = await acknowledgement_docs.act(db, ack_id, ApprovalAction.RETURNED,
                                            "Photo of item 2 is blurred", people[605])
    assert detail["status"] == AckDocStatus.RETURNED_FOR_CORRECTION.value
    assert detail["can_resubmit"] is False                # the OE is not the submitter
    mine = await acknowledgement_docs.detail(db, ack_id, people[606])
    assert mine["can_resubmit"] and mine["can_withdraw"]

    detail = await acknowledgement_docs.resubmit(db, ack_id, people[606])
    assert detail["status"] == AckDocStatus.PENDING_APPROVAL.value
    detail = await acknowledgement_docs.withdraw(db, ack_id, None, people[606])
    assert detail["status"] == AckDocStatus.WITHDRAWN.value
    assert receipt == []
    assert (await acknowledgement_docs.open_for_indents(db, [indent.id])) == {}


# --------------------------------------------------------------------------- #
#  Approval starts ABOVE the raiser (2026-12-09)
# --------------------------------------------------------------------------- #

async def _indent_ladder(db, people, policy=None):
    body = dict(project_id=PROJECT, doc_type=DocType.INDENT.value,
                rungs=[{"position_role_id": rank, "name": RANKS[rank], "is_enabled": True,
                        "conditions": []} for rank in (5, 4, 3)])
    if policy:
        body["self_approval_policy"] = policy
    await ladder_config.save_ladder(db, LadderIn(**body), people[603])
    await db.commit()


async def _submitted_for_lip(db, monkeypatch, people, by=604, post=606):
    _allow(monkeypatch)
    item = await _item(db)
    indent = await service.create_indent(db, IndentCreate(
        raised_for_position_id=post, required_date=_due(),
        items=[IndentItemIn(item_id=item.id, quantity=5)]), people[by])
    await db.commit()
    await service.submit_indent(db, indent.id, people[by])
    await db.commit()
    from sqlalchemy import select
    from app.platform.workflow.models import Action, Instance
    instance = (await db.execute(select(Instance).where(
        Instance.doc_type == DocType.INDENT.value, Instance.doc_id == indent.id))).scalar_one()
    actions = (await db.execute(select(Action).where(
        Action.instance_id == instance.id).order_by(Action.id))).scalars().all()
    return indent, instance, actions


@pytest.mark.parametrize("policy", [None, "CREATOR_ALLOWED"])
async def test_a_dm_raising_for_an_lip_goes_straight_to_the_rm(db, monkeypatch, policy):
    """LIP Badangi → OE Kadiri → DM Anantapur (the raiser) → RM. The OE works under the
    DM and the DM decided by raising it, so the RM is first — never the OE, and never
    the DM of another district (DM Kurnool, 614)."""
    people = await _org(db)
    await _indent_ladder(db, people, policy)

    indent, instance, actions = await _submitted_for_lip(db, monkeypatch, people)

    assert instance.current_stage_name == "Regional Manager"
    approvers = [i for link in instance.resolved_chain if isinstance(link, dict)
                 for i in (link.get("approver_ids") or [])]
    assert approvers == [603]
    assert 605 not in approvers and 614 not in approvers and 604 not in approvers
    submitted = next(a for a in actions if a.action == "SUBMITTED")
    assert submitted.actor_id == 604 and submitted.actor_position == "DM Anantapur"
    skipped = [a for a in actions if a.action == "SKIPPED"]
    assert [a.stage_name for a in skipped] == ["OE", "District Manager"]
    assert "Decided by raising it" in skipped[-1].comments
    assert indent.status == "PENDING_APPROVAL"

    # The journey names the raiser's own post, never the store keeper's, and lists
    # the levels not asked in its history.
    if policy is None:
        journey = await service.indent_journey(db, indent.id, people[604])
        assert journey["requested_by_name"] == indent.requested_by_name
        assert journey["requested_by_position"] == "DM Anantapur"
        draft = next(s for s in journey["stages"] if s["title"] == "Draft created")
        assert draft["position_name"] == "DM Anantapur"


async def test_raised_for_yourself_is_unchanged(db, monkeypatch):
    """The OE raising his own indent still climbs from himself: DM, then RM."""
    people = await _org(db)
    await _indent_ladder(db, people)
    item = await _item(db)
    indent = await service.create_indent(db, IndentCreate(
        required_date=_due(), items=[IndentItemIn(item_id=item.id, quantity=5)]),
        people[605])
    await db.commit()
    await service.submit_indent(db, indent.id, people[605])
    from sqlalchemy import select
    from app.platform.workflow.models import Instance
    instance = (await db.execute(select(Instance).where(
        Instance.doc_id == indent.id))).scalar_one()
    assert instance.current_stage_name == "District Manager"


async def test_an_rm_raising_two_levels_down_with_nobody_above_is_approved(db, monkeypatch):
    """The RM tops this ladder. Raising for the LIP two levels down, there is nobody left
    to ask, so the indent is approved on submit — not sent to a stand-in."""
    people = await _org(db)
    await _indent_ladder(db, people)
    monkeypatch.setattr(service, "_fulfil", AsyncMock())
    indent, instance, _ = await _submitted_for_lip(db, monkeypatch, people, by=603)
    assert instance.status == "APPROVED"
    assert indent.status == "APPROVED"


async def test_the_raiser_is_never_the_holder_of_the_post_he_raises_for(db, monkeypatch):
    """HCM lists the DM against both LIP posts as well (additional charge). On the held
    post the real store keeper is still its holder; the vacant post stays vacant — the
    DM is not quietly made its receiver, and the post's own office decides."""
    from app.platform.hcm.models import HcmOffice
    people = await _org(db)
    _allow(monkeypatch)
    db.add(HcmOffice(id=77, name="AP-104-MMU-Mudigubba-AP39UH4792", is_active=True,
                     raw={}, synced_at=utcnow()))
    (await db.get(HcmPosition, 607)).office_id = 77
    for aid, pid in ((9606, 606), (9607, 607)):
        db.add(HcmPositionAssignment(id=aid, employee_id=604, position_id=pid,
                                     is_active=True, is_primary=False, synced_at=utcnow()))
    await db.commit()
    item = await _item(db)

    held = await service.create_indent(db, IndentCreate(
        raised_for_position_id=606, required_date=_due(),
        items=[IndentItemIn(item_id=item.id, quantity=5)]), people[604])
    vacant = await service.create_indent(db, IndentCreate(
        raised_for_position_id=607, required_date=_due(),
        items=[IndentItemIn(item_id=item.id, quantity=5)]), people[604])

    assert held.raised_for_employee_id == 606
    assert vacant.raised_for_employee_id is None
    assert vacant.office_id == 77                         # the post's office, not the DM's
    assert vacant.vehicle_number == "AP39UH4792"          # the post's vehicle, off its office
    assert held.vehicle_number is None                    # an office with no vehicle in it
    assert await service.can_receive(db, vacant, people[604])

    options = {o["position_id"]: o for o in
               (await raise_for.options(db, people[604]))["items"]}
    assert options[606]["holder_id"] == 606 and options[606]["also_held_by_you"]
    assert options[607]["is_vacant"] and options[607]["also_held_by_you"]
    assert options[607]["vehicle_number"] == "AP39UH4792"
    assert options[604]["is_self"] and options[604]["holder_id"] == 604
