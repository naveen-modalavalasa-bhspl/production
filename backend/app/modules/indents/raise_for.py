"""Raising an indent FOR a position that reports to yours (2026-12-08).

THE RULE: a login whose job profile carries `indent.create_for_reportee` may raise an
indent for any ACTIVE position under the position they are working in, at any depth
of HCM's reporting tree (`hcm_positions.parent_position_id`). Nobody else may, and
the server decides it — the picker only offers what the save accepts.

WHAT IT MEANS: the indent becomes that position's indent. Everything downstream already
reads `indent.position_id`, so moving that one value moves all of it at once:

  * the delivery point (`service.str_destination_point`) is the reporting position's;
  * the approval ladder climbs from the reporting position, and the engine's
    `_skip_stages_below_raiser` skips the rungs under the raiser and auto-signs the
    raiser's own — they outrank them and already decided by raising it;
  * office, department, project and region (monthly grouping) are that position's;
  * item eligibility tags and the monthly-indent window are checked for that position.

The raiser stays `requested_by_*` — the person accountable for the request — and the
hat they raised it in is kept on `raised_by_position_*`, so their own lists still show
it. `raised_for_*` snapshots the position and whoever held it at the time.

HOW: every one of those readers takes a "user" and reads `id`, `active_position_id`,
`office_id`, `project_id`, `department_id` off it. `subject_for` builds that object for
the reporting position (its holder, or the raiser's id when the post is vacant), so no
reader needed a second code path.

Stock transfer requests are out of scope on purpose: an STR's source list is built
from the RAISER's own rank, and raising one for somebody else would need its own rules.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from types import SimpleNamespace

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import PermissionError_, ValidationError
from app.modules.inventory.models import PositionLocation
from app.platform.hcm.models import (
    HcmDepartment, HcmEmployee, HcmOffice, HcmPosition, HcmPositionAssignment,
)
from app.platform.rbac import permissions as perms
from app.platform.rbac import service as rbac_service
from app.shared.models.warehouse import Warehouse

#: The deepest reporting tree walked. The live tree is six levels at its tallest; the
#: bound is a guard against a cycle the seen-set somehow misses, not a business rule.
MAX_DEPTH = 25

NOT_UNDER_YOU = ("You can raise indents only for yourself or for positions that report "
                 "to yours. {name} does not report to your position.")
NO_PERMISSION = ("Your job profile does not allow raising indents for other positions. "
                 "Ask an administrator to tick “Raise indents for positions that report "
                 "to yours” on Settings > Job Profiles.")
NO_STR = ("A stock transfer request is raised by the point that needs the stock. "
          "Raise it from that position, or raise an ordinary indent for it.")


#: A registration number at the END of an office name — "AP-104-MMU-Badangi-AP39UH4792".
#: An LIP's vehicle is carried that way in HCM; the indent form reads it with the same
#: pattern (`displayFormat.splitDeliveryOffice`).
_VEHICLE_AT_END = re.compile(
    r"(?:^|[\s,\u2013\u2014-])([a-z]{2}\s*-?\s*\d{1,2}\s*-?\s*[a-z]{1,3}\s*-?\s*\d{4})\s*$",
    re.IGNORECASE)


def vehicle_from_office(office_name: str | None) -> str | None:
    """The vehicle registration an office name ends in, or None."""
    match = _VEHICLE_AT_END.search((office_name or "").strip())
    return re.sub(r"\s+", "", match.group(1)) if match else None


def comparable_vehicle(value: str | None) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", value or "").upper()


@dataclass(frozen=True)
class Target:
    """A validated reporting position an indent is being raised for."""
    position_id: int
    position_name: str
    holder_id: int | None
    holder_name: str | None
    #: The hat the raiser filled it in, snapshotted for the trail.
    raiser_position_name: str | None
    #: The stand-in "user" every reader of the requester's context is given.
    subject: SimpleNamespace


async def may_raise_for_others(db: AsyncSession, user) -> bool:
    granted = await rbac_service.get_user_permissions(
        db, user, getattr(user, "active_position_id", None))
    return perms.INDENT_CREATE_FOR_REPORTEE in granted


async def _tree(db: AsyncSession, root_id: int) -> dict[int, tuple[int, int]]:
    """{position id: (depth below root, parent id)} for every ACTIVE position under
    `root_id`. Breadth-first with a seen-set (the live mirror has cycles), one query
    per level — a District Manager's tree is three round trips, not one per post."""
    found: dict[int, tuple[int, int]] = {}
    seen = {root_id}
    frontier = [root_id]
    depth = 0
    while frontier and depth < MAX_DEPTH:
        depth += 1
        rows = (await db.execute(
            select(HcmPosition.id, HcmPosition.parent_position_id).where(
                HcmPosition.parent_position_id.in_(frontier),
                HcmPosition.is_active.is_(True),
            )
        )).all()
        frontier = []
        for child_id, parent_id in rows:
            if child_id in seen:
                continue
            seen.add(child_id)
            found[child_id] = (depth, parent_id)
            frontier.append(child_id)
    return found


async def reporting_position_ids(db: AsyncSession, user) -> set[int]:
    root = getattr(user, "active_position_id", None)
    if root is None:
        return set()
    cache = db.info.setdefault("raise_for_tree", {}) if isinstance(
        getattr(db, "info", None), dict) else {}
    if root not in cache:
        cache[root] = await _tree(db, root)
    return set(cache[root])


async def _holders(db: AsyncSession, position_ids, *,
                   exclude_employee_id: int | None = None,
                   ) -> dict[int, tuple[int, str, str | None]]:
    """{position id: (employee id, name, code)} — the primary active holder of each.

    `exclude_employee_id` leaves the RAISER out (2026-12-09). HCM can list a District
    Manager against a store keeper's post as well (additional charge); counted as its
    holder, he became the indent's receiver, its office and SAC were his, and the real
    store keeper never saw it. The person raising FOR a post is never its holder: a post
    only he is listed on is vacant, which the vacant-post rule already covers — he
    receives it himself.
    """
    ids = list(position_ids)
    if not ids:
        return {}
    query = (
        select(HcmPositionAssignment.position_id, HcmEmployee.id,
               HcmEmployee.full_name, HcmEmployee.emp_code)
        .join(HcmEmployee, HcmEmployee.id == HcmPositionAssignment.employee_id)
        .where(HcmPositionAssignment.position_id.in_(ids),
               HcmPositionAssignment.is_active.is_(True),
               HcmEmployee.is_active.is_(True))
        .order_by(HcmPositionAssignment.is_primary.desc(), HcmPositionAssignment.id)
    )
    if exclude_employee_id is not None:
        query = query.where(HcmEmployee.id != exclude_employee_id)
    rows = (await db.execute(query)).all()
    out: dict[int, tuple[int, str, str | None]] = {}
    for position_id, employee_id, name, code in rows:
        out.setdefault(position_id, (employee_id, name, code))
    return out


async def holder_of(db: AsyncSession, position_id: int | None, *,
                    exclude_employee_id: int | None = None) -> int | None:
    """The employee holding this position now, or None when it is vacant."""
    if position_id is None:
        return None
    found = await _holders(db, [position_id], exclude_employee_id=exclude_employee_id)
    return found[position_id][0] if position_id in found else None


async def _delivery_points(db: AsyncSession, positions) -> dict[int, dict]:
    """Where each position's indents are delivered, in ONE query for the whole tree.

    The same rule as `service.str_destination_point`, read in bulk: the shelf the post
    holds (an LIP/MDP link only counts for the post in the stocking section), else its
    primary link, else any link, else the stocking point of its office.
    """
    by_id = {p.id: p for p in positions}
    if not by_id:
        return {}
    rows = (await db.execute(
        select(PositionLocation.position_id, PositionLocation.is_primary,
               PositionLocation.section_name, Warehouse.id, Warehouse.code,
               Warehouse.name, Warehouse.warehouse_type)
        .join(Warehouse, Warehouse.id == PositionLocation.warehouse_id)
        .where(PositionLocation.position_id.in_(list(by_id)),
               PositionLocation.is_active == 1, Warehouse.is_active.is_(True))
        .order_by(PositionLocation.position_id, PositionLocation.is_primary.desc(),
                  Warehouse.id)
    )).all()
    from app.modules.inventory.locations import _holds_shelf, tier_label, tier_of

    def point(warehouse_id, code, name, warehouse_type):
        return {"warehouse_id": warehouse_id, "warehouse_code": code,
                "warehouse_name": name, "warehouse_type": warehouse_type,
                "tier_label": tier_label(tier_of(warehouse_type))}

    held: dict[int, dict] = {}
    linked: dict[int, dict] = {}
    for position_id, _primary, section, wid, code, name, wtype in rows:
        if position_id not in held and _holds_shelf(wtype, section):
            held[position_id] = point(wid, code, name, wtype)
        linked.setdefault(position_id, point(wid, code, name, wtype))

    missing_offices = {p.office_id for pid, p in by_id.items()
                       if pid not in held and pid not in linked and p.office_id}
    by_office: dict[int, dict] = {}
    if missing_offices:
        for wid, code, name, wtype, office_id in (await db.execute(
            select(Warehouse.id, Warehouse.code, Warehouse.name, Warehouse.warehouse_type,
                   Warehouse.office_id)
            .where(Warehouse.office_id.in_(missing_offices), Warehouse.is_active.is_(True))
            .order_by(Warehouse.id)
        )).all():
            by_office.setdefault(office_id, point(wid, code, name, wtype))
    return {pid: held.get(pid) or linked.get(pid) or by_office.get(p.office_id)
            for pid, p in by_id.items()}


async def options(db: AsyncSession, user, *, search: str | None = None) -> dict:
    """Who this login may raise an indent for: themselves first, then every position
    under theirs, nearest first. Everything the picker shows in one response."""
    own_id = getattr(user, "active_position_id", None)
    allowed = await may_raise_for_others(db, user)
    tree = await _tree(db, own_id) if (allowed and own_id is not None) else {}
    ids = ([own_id] if own_id is not None else []) + list(tree)
    positions = list((await db.execute(
        select(HcmPosition).where(HcmPosition.id.in_(ids or [0]))
    )).scalars().all())
    by_id = {p.id: p for p in positions}
    holders = {
        **await _holders(db, [i for i in ids if i != own_id], exclude_employee_id=user.id),
        **({own_id: (user.id, getattr(user, "full_name", None),
                     getattr(user, "emp_code", None))} if own_id is not None else {}),
    }
    also_mine = await _also_held_by(db, [i for i in ids if i != own_id], user.id)
    points = await _delivery_points(db, positions)
    office_ids = {p.office_id for p in positions if p.office_id}
    office_rows = (await db.execute(
        select(HcmOffice.id, HcmOffice.name, HcmOffice.raw)
        .where(HcmOffice.id.in_(office_ids or {0}))
    )).all()
    offices = {oid: name for oid, name, _raw in office_rows}
    from app.platform.hcm import mappers
    office_sacs = {oid: mappers.office_sac(raw) for oid, _name, raw in office_rows}
    from app.modules.inventory.enums import LocationTier
    from app.modules.inventory.locations import tier_of
    bottom = max(LocationTier)
    department_ids = {p.department_id for p in positions if p.department_id}
    departments = dict((await db.execute(
        select(HcmDepartment.id, HcmDepartment.name)
        .where(HcmDepartment.id.in_(department_ids or {0}))
    )).all())

    needle = (search or "").strip().lower()
    rows = []
    for position_id in ids:
        position = by_id.get(position_id)
        if position is None:
            continue
        depth, parent_id = (0, None) if position_id == own_id else tree[position_id]
        holder = holders.get(position_id)
        row = {
            "position_id": position_id,
            "position_name": position.name,
            "role_name": position.role_name,
            "holder_id": holder[0] if holder else None,
            "holder_name": holder[1] if holder else None,
            "holder_code": holder[2] if holder else None,
            "is_self": position_id == own_id,
            "is_vacant": holder is None,
            "depth": depth,
            "reports_to_position_id": parent_id,
            "reports_to_position_name": by_id[parent_id].name if parent_id in by_id else None,
            "office_name": offices.get(position.office_id),
            "department_name": departments.get(position.department_id),
            "delivery_point": points.get(position_id),
            # What the form asks for this post (2026-12-09): the bottom rung runs a
            # vehicle and carries a service area code, so they are shown whoever raises
            # it. The vehicle rides at the end of the office name, read on screen by the
            # same rule as one's own indent.
            "needs_vehicle_and_sac": (
                None if points.get(position_id) is None
                else tier_of(points[position_id]["warehouse_type"]) == bottom),
            "office_sac": office_sacs.get(position.office_id),
            "vehicle_number": vehicle_from_office(offices.get(position.office_id)),
            "also_held_by_you": position_id in also_mine,
        }
        if needle and not position_id == own_id and needle not in " ".join(
                str(v or "") for v in (
                    row["position_name"], row["role_name"], row["holder_name"],
                    row["holder_code"], row["office_name"],
                    (row["delivery_point"] or {}).get("warehouse_name"),
                )).lower():
            continue
        rows.append(row)
    rows.sort(key=lambda r: (not r["is_self"], r["depth"], r["position_name"] or ""))
    return {"can_raise_for_others": allowed, "items": rows,
            "reporting_total": len(tree)}


async def subject_for(db: AsyncSession, user, position_id: int,
                      holder: tuple[int, str, str | None] | None) -> SimpleNamespace:
    """The stand-in "user" for a reporting position — see the module docstring.

    The holder's own HCM record supplies office, region and project where the position
    leaves them empty (rule 8: the project is on the employee). A vacant post falls back
    to the raiser's project: everything under a District Manager is in their project,
    and leaving it empty would number the indent under no project at all.
    """
    position = await db.get(HcmPosition, position_id)
    employee = await db.get(HcmEmployee, holder[0]) if holder else None
    # The POST's office first (2026-12-09): the indent is for the post, and its SAC,
    # vehicle and delivery belong to where the post sits. The holder's own record is
    # only the fallback for a post HCM left without an office.
    office_id = (position.office_id or getattr(employee, "office_id", None))
    office_name = (getattr(employee, "office_name", None)
                   if office_id == getattr(employee, "office_id", None) else None)
    if office_name is None and office_id is not None:
        office = await db.get(HcmOffice, office_id)
        office_name = office.name if office else None
    return SimpleNamespace(
        id=employee.id if employee else user.id,
        full_name=employee.full_name if employee else getattr(user, "full_name", None),
        emp_code=employee.emp_code if employee else getattr(user, "emp_code", None),
        active_position_id=position_id,
        department_id=(position.department_id or getattr(employee, "department_id", None)
                       or getattr(user, "department_id", None)),
        office_id=office_id,
        office_name=office_name,
        project_id=(position.project_id or getattr(employee, "project_id", None)
                    or getattr(user, "project_id", None)),
        project_name=(position.project_name or getattr(employee, "project_name", None)
                      or getattr(user, "project_name", None)),
    )


async def resolve(db: AsyncSession, user, position_id: int | None, *,
                  indent_type: str | None = None) -> Target | None:
    """The validated target, or None when the indent is the raiser's own.

    Refuses rather than narrows: a position outside the raiser's tree, a raiser whose
    profile does not carry the permission, and an STR are each told why.
    """
    own_id = getattr(user, "active_position_id", None)
    if position_id is None or position_id == own_id:
        return None
    from app.modules.indents.enums import IndentType

    if indent_type == IndentType.STR.value:
        raise ValidationError(NO_STR)
    if not await may_raise_for_others(db, user):
        raise PermissionError_(NO_PERMISSION)
    position = await db.get(HcmPosition, position_id)
    if position is None or not position.is_active:
        raise ValidationError(f"Unknown or inactive position: {position_id}")
    if position_id not in await reporting_position_ids(db, user):
        raise PermissionError_(NOT_UNDER_YOU.format(name=position.name))
    holder = (await _holders(db, [position_id], exclude_employee_id=user.id)
              ).get(position_id)
    own = await db.get(HcmPosition, own_id) if own_id is not None else None
    return Target(
        position_id=position_id,
        position_name=position.name,
        holder_id=holder[0] if holder else None,
        holder_name=holder[1] if holder else None,
        raiser_position_name=own.name if own else None,
        subject=await subject_for(db, user, position_id, holder),
    )


async def subject_of_indent(db: AsyncSession, indent, user):
    """Who an EXISTING indent's eligibility and monthly checks are asked about: its
    reporting position when it was raised for one, else the login itself."""
    position_id = getattr(indent, "raised_for_position_id", None)
    if position_id is None:
        return user
    holder = (await _holders(db, [position_id],
                             exclude_employee_id=getattr(indent, "requested_by_id", None))
              ).get(position_id)
    return await subject_for(db, user, position_id, holder)


async def _also_held_by(db: AsyncSession, position_ids, employee_id: int) -> set[int]:
    """The posts in this list HCM ALSO lists the raiser against (additional charge),
    so the picker can say why such a post reads as vacant."""
    ids = list(position_ids)
    if not ids:
        return set()
    return set((await db.execute(
        select(HcmPositionAssignment.position_id)
        .where(HcmPositionAssignment.position_id.in_(ids),
               HcmPositionAssignment.employee_id == employee_id,
               HcmPositionAssignment.is_active.is_(True))
    )).scalars().all())


def stamp(indent, target: Target | None, user) -> None:
    """Write who the indent was raised for, and in which hat. No-op for one's own."""
    if target is None:
        return
    indent.raised_for_position_id = target.position_id
    indent.raised_for_position_name = target.position_name
    indent.raised_for_employee_id = target.holder_id
    indent.raised_for_employee_name = target.holder_name
    indent.raised_by_position_id = getattr(user, "active_position_id", None)
    indent.raised_by_position_name = target.raiser_position_name


def raised_for_condition(Indent, user):
    """Rows this login is a party to through raise-for: indents raised in the hat they
    are wearing for somebody under them, and indents raised for the post they hold.
    OR-ed into every indent reader beside "I raised it"."""
    from sqlalchemy import or_

    position_id = getattr(user, "active_position_id", None)
    if position_id is None:
        from sqlalchemy import false
        return false()
    return or_(
        and_(Indent.requested_by_id == user.id,
             Indent.raised_by_position_id == position_id),
        Indent.raised_for_position_id == position_id,
    )


async def can_receive(db: AsyncSession, indent, user) -> bool | None:
    """Who may acknowledge receipt of an indent raised for somebody (decision 3).

    The post it was raised for is held → its holder AND the raiser.
    The post is vacant → ONLY the raiser.
    Returns None for an indent raised for oneself, so the caller keeps its own rule.
    """
    position_id = getattr(indent, "raised_for_position_id", None)
    if position_id is None:
        return None
    if indent.requested_by_id == user.id:
        return True
    holder = await holder_of(db, position_id, exclude_employee_id=indent.requested_by_id)
    return holder is not None and holder == user.id

