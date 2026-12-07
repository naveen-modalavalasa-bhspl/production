"""The invoice for goods a site has ACKNOWLEDGED (2026-12-05).

Raised off the Acknowledgements list, only once something on the indent has been
signed for — in part or in full. Nothing is stored: the invoice is READ off the
documents that already say what happened, so it can never disagree with them.

- **What is billed** is `ind_indent_items.received_qty` — the quantity the site signed
  for, the same figure the acknowledgement screen shows. Nothing dispatched but not yet
  acknowledged is billed.
- **Which batch and brand it was** comes from the posted material-issue lines that
  served each indent line (`out_issue_items.indent_item_id`). The signed quantity is
  spread over those lines in order — issues the site acknowledged first, then the rest
  — so one indent line served from two batches, or as two brands, is two invoice rows.
- **The price is always stated** (`_price`): the batch's own purchase rate, else the
  rate on the GRN line that created the batch, else the issue line's rate, else the
  rate the stock ledger costed the issue at, else the item's purchase price. The source
  is served with every row and shown on screen; the PDF leaves it out.
- **GST** is read off the item's HSN code (`mst_hsn_codes.gst_rate`), never copied.

The PDF wears the same house style as the PO and RFQ copies (`procurement/
vendor_documents.py`: letterhead, colour sweep, title band, footer). The seller block
is Settings > Company (name, legal name, GSTIN, address, phone, email).
"""
from __future__ import annotations

from collections import OrderedDict
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from io import BytesIO

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.exceptions import NotFoundError, ValidationError
from app.modules.warehouse import models as m
from app.modules.warehouse.enums import (
    SINGLE_ISSUE_REF_TYPES, UNSERVED_ISSUE_STATUSES, DispatchStatus, IssueStatus,
)
from app.shared.models.master import HsnCode, Item
from app.shared.models.warehouse import Warehouse

ZERO = Decimal("0")
CENT = Decimal("0.01")

#: Where a row's price came from, in the words the invoice prints.
PRICE_SOURCES = {
    "BATCH": "Batch rate",
    "GRN": "GRN rate",
    "ISSUE": "Issue rate",
    "LEDGER": "Stock cost",
    "ITEM": "Item price",
    "NONE": "Not priced",
}


def _d(value) -> Decimal:
    try:
        return Decimal(str(value)) if value is not None else ZERO
    except Exception:  # noqa: BLE001 - a bad figure is no figure
        return ZERO


def _money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


async def _price(db: AsyncSession, cache: dict, *, item_id: int, batch_id, batch_no,
                 issue_id, issue_rate, item_price) -> tuple[Decimal, str]:
    """The unit price of one issued pick, and where it came from. Never fails."""
    key = (item_id, batch_id or 0, (batch_no or "").strip().lower(), issue_id or 0)
    if key in cache:
        return cache[key]

    answer: tuple[Decimal, str] | None = None
    batch = None
    if batch_id:
        batch = await db.get(m.Batch, batch_id)
    if batch is None and (batch_no or "").strip():
        batch = (await db.execute(
            select(m.Batch).where(m.Batch.item_id == item_id,
                                  m.Batch.batch_no == batch_no.strip())
            .order_by(m.Batch.id.desc()).limit(1))).scalars().first()
    if batch is not None and _d(batch.rate) > ZERO:
        answer = (_d(batch.rate), "BATCH")
    if answer is None and batch is not None and batch.grn_id:
        rate = await db.scalar(
            select(m.ReceiptItem.rate).where(
                m.ReceiptItem.receipt_id == batch.grn_id,
                m.ReceiptItem.item_id == item_id,
                m.ReceiptItem.batch_no == batch.batch_no,
                m.ReceiptItem.rate > 0).limit(1))
        if _d(rate) > ZERO:
            answer = (_d(rate), "GRN")
    if answer is None and _d(issue_rate) > ZERO:
        answer = (_d(issue_rate), "ISSUE")
    if answer is None and issue_id:
        from app.modules.inventory.models import StockMovement
        stmt = (select(StockMovement.rate).where(
            StockMovement.ref_id == issue_id, StockMovement.item_id == item_id,
            StockMovement.direction == "OUT", StockMovement.rate > 0)
            .order_by(StockMovement.id.desc()).limit(1))
        if batch_id:
            stmt = stmt.where(StockMovement.batch_id == batch_id)
        rate = await db.scalar(stmt)
        if _d(rate) > ZERO:
            answer = (_d(rate), "LEDGER")
    if answer is None and _d(item_price) > ZERO:
        answer = (_d(item_price), "ITEM")
    cache[key] = answer or (ZERO, "NONE")
    return cache[key]


async def _company(db: AsyncSession):
    from app.platform.settings.service import get_company_letterhead
    try:
        return await get_company_letterhead(db)
    except Exception:  # noqa: BLE001 - a missing settings row must not stop a bill
        from app.platform.settings.schemas import CompanySettings
        return CompanySettings()


async def _items_and_hsn(db: AsyncSession, item_ids: set[int]):
    """The item rows, and a lookup giving each item's HSN code and GST rate."""
    items = {row.id: row for row in (await db.execute(
        select(Item).where(Item.id.in_(item_ids)))).scalars().all()} if item_ids else {}
    hsn_ids = {i.hsn_id for i in items.values() if getattr(i, "hsn_id", None)}
    hsn_codes = {i.hsn_code for i in items.values() if getattr(i, "hsn_code", None)}
    hsn_rows = list((await db.execute(select(HsnCode).where(or_(
        HsnCode.id.in_(hsn_ids or {0}), HsnCode.code.in_(hsn_codes or {""}))))).scalars().all())
    hsn_by_id = {h.id: h for h in hsn_rows}
    hsn_by_code = {h.code: h for h in hsn_rows}

    def _hsn(item):
        if item is None:
            return None, ZERO
        row = hsn_by_id.get(getattr(item, "hsn_id", None)) or hsn_by_code.get(
            getattr(item, "hsn_code", None))
        return (getattr(item, "hsn_code", None) or (row.code if row else None),
                _d(row.gst_rate) if row else ZERO)

    return items, _hsn


def _priced_lines(rows) -> tuple[list[dict], Decimal, Decimal]:
    """Number the rows and work out taxable value, GST and amount on each."""
    out_lines = []
    subtotal = tax_total = ZERO
    for index, row in enumerate(rows, start=1):
        taxable = _money(row["quantity"] * row["rate"])
        tax = _money(taxable * row["gst_rate"] / Decimal(100))
        subtotal += taxable
        tax_total += tax
        out_lines.append({**row, "line_no": index, "taxable_amount": taxable,
                          "gst_amount": tax, "total_amount": taxable + tax})
    return out_lines, subtotal, tax_total


def _seller(company, from_wh, fallback_name) -> dict:
    return {
        "name": company.legal_name or company.name,
        "trade_name": company.name,
        "gstin": company.gstin,
        "address": company.address,
        "phone": company.phone,
        "email": company.email,
        "dispatched_from": from_wh.name if from_wh else fallback_name,
        "dispatched_from_address": from_wh.address if from_wh else None,
    }


async def build_invoice(db: AsyncSession, indent_id: int) -> dict:
    """The invoice for one indent, as data. Refused until something is acknowledged."""
    from app.modules.indents.models import Indent

    indent = (await db.execute(
        select(Indent).options(selectinload(Indent.items))
        .where(Indent.id == indent_id))).scalars().first()
    if indent is None:
        raise NotFoundError(f"Indent {indent_id} not found")

    lines = [line for line in indent.items if not getattr(line, "is_excluded", False)]
    received = {line.id: _d(line.received_quantity) for line in lines}
    if sum(received.values(), ZERO) <= ZERO:
        raise ValidationError(
            f"Nothing on {indent.indent_no} has been acknowledged yet — the invoice is "
            f"available once goods are signed for, in part or in full.")

    # Every posted issue that served this indent, acknowledged ones first.
    issues = list((await db.execute(
        select(m.MaterialIssue).options(selectinload(m.MaterialIssue.items))
        .where(m.MaterialIssue.indent_id == indent.id,
               m.MaterialIssue.is_stock_posted.is_(True),
               m.MaterialIssue.status.notin_(UNSERVED_ISSUE_STATUSES))
        .order_by(m.MaterialIssue.id))).scalars().all())
    issues.sort(key=lambda i: (i.status != IssueStatus.ACKNOWLEDGED.value, i.id))

    items, _hsn = await _items_and_hsn(db, {line.item_id for line in lines})

    # Picks available to each indent line: (issue, issue line, how much it can bill).
    picks_by_line: dict[int, list] = {line.id: [] for line in lines}
    loose_by_item: dict[int, list] = {}
    for issue in issues:
        for pick in issue.items:
            qty = _d(pick.issued_qty) - _d(pick.returned_qty)
            if qty <= ZERO:
                continue
            entry = [issue, pick, qty]
            if pick.indent_item_id and pick.indent_item_id in picks_by_line:
                picks_by_line[pick.indent_item_id].append(entry)
            else:
                loose_by_item.setdefault(pick.item_id, []).append(entry)

    cache: dict = {}
    rows: "OrderedDict[tuple, dict]" = OrderedDict()

    async def _add(line, qty: Decimal, *, issue=None, pick=None):
        item = items.get(line.item_id)
        source = pick or line
        rate, rate_source = await _price(
            db, cache, item_id=line.item_id,
            batch_id=getattr(pick, "batch_id", None), batch_no=getattr(pick, "batch_no", None),
            issue_id=getattr(issue, "id", None), issue_rate=getattr(pick, "rate", None),
            item_price=getattr(item, "purchase_price", None))
        hsn, gst_rate = _hsn(item)
        brand = (getattr(source, "brand_name", None) or getattr(line, "brand_name", None))
        variant = (getattr(source, "variant_name", None) or getattr(line, "variant_name", None))
        model = (getattr(source, "model_name", None) or getattr(line, "model_name", None))
        key = (line.id, brand or "", variant or "", model or "",
               (getattr(pick, "batch_no", None) or "").strip(), rate)
        row = rows.get(key)
        if row is None:
            row = rows[key] = {
                "indent_item_id": line.id,
                "item_id": line.item_id,
                "item_code": line.item_code,
                "item_name": line.item_name,
                "uom_code": line.uom_code or getattr(item, "uom_code", None),
                "hsn_code": hsn,
                "brand_name": brand, "variant_name": variant, "model_name": model,
                "batch_no": getattr(pick, "batch_no", None),
                "expiry_date": getattr(pick, "expiry_date", None),
                "issue_nos": [],
                "quantity": ZERO,
                "rate": rate,
                "price_source": rate_source,
                "price_source_label": PRICE_SOURCES[rate_source],
                "gst_rate": gst_rate,
            }
        row["quantity"] += qty
        if issue is not None and issue.issue_no not in row["issue_nos"]:
            row["issue_nos"].append(issue.issue_no)

    for line in lines:
        remaining = received[line.id]
        if remaining <= ZERO:
            continue
        candidates = picks_by_line[line.id] + loose_by_item.get(line.item_id, [])
        for entry in candidates:
            if remaining <= ZERO:
                break
            issue, pick, left = entry
            take = min(left, remaining)
            if take <= ZERO:
                continue
            entry[2] = left - take
            remaining -= take
            await _add(line, take, issue=issue, pick=pick)
        if remaining > ZERO:
            # Signed for, but no issue line says which batch: still billed, at the
            # item's own price, so the invoice never omits acknowledged goods.
            await _add(line, remaining)

    out_lines, subtotal, tax_total = _priced_lines(rows.values())

    # Acknowledged-for status: full when every line is signed for to its approved qty.
    def _owed(line) -> Decimal:
        return _d(line.approved_quantity) or _d(line.quantity)
    full = all(received[line.id] >= _owed(line) for line in lines if _owed(line) > ZERO)

    # Consignments that carried the issues, for the reference block and ship-to.
    issue_ids = [i.id for i in issues]
    dispatches = []
    if issue_ids:
        dispatches = list((await db.execute(
            select(m.Dispatch).where(or_(
                and_(m.Dispatch.ref_type.in_(SINGLE_ISSUE_REF_TYPES),
                     m.Dispatch.ref_id.in_(issue_ids)),
                select(m.DispatchSource.id).where(
                    m.DispatchSource.dispatch_id == m.Dispatch.id,
                    m.DispatchSource.issue_id.in_(issue_ids)).exists(),
            )).order_by(m.Dispatch.id))).scalars().all())

    ack_times = [t for t in ([i.acknowledged_at for i in issues]
                             + [d.acknowledged_at for d in dispatches]) if t]
    last_ack = max(ack_times) if ack_times else None
    invoice_date = (last_ack.date() if isinstance(last_ack, datetime) else date.today())

    # Ship-to: the point the last consignment was bound for, else the indent's own.
    last = dispatches[-1] if dispatches else None
    ship_wh_id = (last.to_warehouse_id if last else None) or indent.warehouse_id
    ship_wh = await db.get(Warehouse, ship_wh_id) if ship_wh_id else None
    from_wh_id = issues[0].warehouse_id if issues else None
    from_wh = await db.get(Warehouse, from_wh_id) if from_wh_id else None

    company = await _company(db)
    org_name = getattr(indent, "organization_name", None)
    org_dept = getattr(indent, "org_department_name", None)

    return {
        "invoice_no": f"INV-{indent.indent_no}",
        "invoice_date": invoice_date,
        "acknowledgement_status": "FULL" if full else "PARTIAL",
        "indent_id": indent.id,
        "indent_no": indent.indent_no,
        "indent_date": indent.indent_date,
        "indent_type": indent.indent_type,
        "document_kind": "INDENT",
        "seller": _seller(company, from_wh, issues[0].warehouse_name if issues else None),
        "bill_to": {
            "name": org_name or company.legal_name or company.name,
            "gstin": company.gstin,
            "project": indent.project_name,
            "department": org_dept or indent.department_name,
            "office": indent.office_name,
            "requested_by": indent.requested_by_name,
            "requested_by_code": indent.requested_by_code,
        },
        "ship_to": {
            "name": (ship_wh.name if ship_wh else
                     (last.to_warehouse_name if last else indent.warehouse_name)),
            "address": ((last.delivery_address if last else None)
                        or (ship_wh.address if ship_wh else None)),
            "contact_person": last.contact_person if last else None,
            "contact_phone": last.contact_phone if last else None,
        },
        "consignment_nos": [d.dispatch_no for d in dispatches],
        "acknowledged_at": last_ack,
        "lines": out_lines,
        "total_quantity": sum((r["quantity"] for r in out_lines), ZERO),
        "subtotal": subtotal,
        "gst_total": tax_total,
        "grand_total": subtotal + tax_total,
        "unpriced_lines": sum(1 for r in out_lines if r["price_source"] == "NONE"),
    }


async def _accepted_on_direct_issue(db: AsyncSession, issue) -> dict[int, Decimal]:
    """What the receiver ACCEPTED on each line of a signed direct issue.

    An issue line has no received column: `acknowledge_direct_issue` writes the count
    onto its audit row (`received`, line id -> quantity). The latest such row is the
    answer. A direct issue signed some other way (a consignment acknowledged as a
    whole, or before the count was recorded) is billed at what was sent.
    """
    from app.platform.settings.models import AuditLog

    sent = {line.id: _d(line.issued_qty) - _d(line.returned_qty) for line in issue.items}
    for changed in (await db.execute(
            select(AuditLog.changed_fields)
            .where(AuditLog.entity_type == "out_issues", AuditLog.entity_id == issue.id)
            .order_by(AuditLog.id.desc()))).scalars().all():
        received = ((changed or {}).get("received") or {}).get("to") \
            if isinstance((changed or {}).get("received"), dict) else None
        if isinstance(received, dict) and received:
            counted = {}
            for key, qty in received.items():
                try:
                    line_id = int(key)
                except (TypeError, ValueError):
                    continue
                if line_id in sent:
                    counted[line_id] = min(_d(qty), sent[line_id])
            return counted
    return {line_id: qty for line_id, qty in sent.items() if qty > ZERO}


async def build_issue_invoice(db: AsyncSession, issue_id: int) -> dict:
    """The invoice for a DIRECT issue (no indent) its receiver has acknowledged.

    Same rules as the indent invoice: only what was signed for is billed, each line
    keeps its own batch and brand, and every row is priced through `_price`.
    """
    issue = (await db.execute(
        select(m.MaterialIssue).options(selectinload(m.MaterialIssue.items))
        .where(m.MaterialIssue.id == issue_id))).scalars().first()
    if issue is None:
        raise NotFoundError(f"Issue {issue_id} not found")
    if issue.indent_id is not None:
        raise ValidationError(
            f"{issue.issue_no} was issued against {issue.indent_no or 'an indent'} — "
            "its invoice is on that indent's acknowledgement.")
    accepted = (await _accepted_on_direct_issue(db, issue)
                if issue.status == IssueStatus.ACKNOWLEDGED.value else {})
    if not issue.is_stock_posted or sum(accepted.values(), ZERO) <= ZERO:
        raise ValidationError(
            f"Nothing on {issue.issue_no} has been acknowledged yet — the invoice is "
            "available once the receiver signs for the goods.")

    lines = [line for line in issue.items if accepted.get(line.id, ZERO) > ZERO]
    items, _hsn = await _items_and_hsn(db, {line.item_id for line in lines})
    cache: dict = {}
    rows: "OrderedDict[tuple, dict]" = OrderedDict()
    for line in lines:
        item = items.get(line.item_id)
        rate, rate_source = await _price(
            db, cache, item_id=line.item_id, batch_id=line.batch_id,
            batch_no=line.batch_no, issue_id=issue.id, issue_rate=line.rate,
            item_price=getattr(item, "purchase_price", None))
        hsn, gst_rate = _hsn(item)
        brand, variant, model = (getattr(line, "brand_name", None),
                                 getattr(line, "variant_name", None),
                                 getattr(line, "model_name", None))
        key = (line.item_id, brand or "", variant or "", model or "",
               (line.batch_no or "").strip(), rate)
        row = rows.get(key)
        if row is None:
            row = rows[key] = {
                "indent_item_id": line.id, "item_id": line.item_id,
                "item_code": line.item_code, "item_name": line.item_name,
                "uom_code": line.uom_code or getattr(item, "uom_code", None),
                "hsn_code": hsn, "brand_name": brand, "variant_name": variant,
                "model_name": model, "batch_no": line.batch_no,
                "expiry_date": line.expiry_date, "issue_nos": [issue.issue_no],
                "quantity": ZERO, "rate": rate, "price_source": rate_source,
                "price_source_label": PRICE_SOURCES[rate_source], "gst_rate": gst_rate,
            }
        row["quantity"] += accepted[line.id]
    out_lines, subtotal, tax_total = _priced_lines(rows.values())

    full = all(accepted.get(line.id, ZERO) >= _d(line.issued_qty) - _d(line.returned_qty)
               for line in issue.items if _d(line.issued_qty) - _d(line.returned_qty) > ZERO)

    dispatches = list((await db.execute(
        select(m.Dispatch).where(or_(
            and_(m.Dispatch.ref_type.in_(SINGLE_ISSUE_REF_TYPES),
                 m.Dispatch.ref_id == issue.id),
            select(m.DispatchSource.id).where(
                m.DispatchSource.dispatch_id == m.Dispatch.id,
                m.DispatchSource.issue_id == issue.id).exists(),
        ), m.Dispatch.status != DispatchStatus.CANCELLED.value)
        .order_by(m.Dispatch.id))).scalars().all())
    last = dispatches[-1] if dispatches else None
    ack_times = [t for t in [issue.acknowledged_at, *(d.acknowledged_at for d in dispatches)] if t]
    last_ack = max(ack_times) if ack_times else None
    invoice_date = last_ack.date() if isinstance(last_ack, datetime) else date.today()

    ship_wh_id = ((last.to_warehouse_id if last else None)
                  or getattr(issue, "destination_warehouse_id", None))
    ship_wh = await db.get(Warehouse, ship_wh_id) if ship_wh_id else None
    from_wh = await db.get(Warehouse, issue.warehouse_id) if issue.warehouse_id else None
    company = await _company(db)

    return {
        "invoice_no": f"INV-{issue.issue_no}",
        "invoice_date": invoice_date,
        "acknowledgement_status": "FULL" if full else "PARTIAL",
        # The acknowledgement screens carry a direct issue in the indent's fields.
        "indent_id": issue.id,
        "indent_no": issue.issue_no,
        "indent_date": issue.issue_date,
        "indent_type": issue.issue_type,
        "document_kind": "ISSUE",
        "seller": _seller(company, from_wh, issue.warehouse_name),
        "bill_to": {
            "name": (getattr(issue, "organization_name", None)
                     or company.legal_name or company.name),
            "gstin": company.gstin,
            "project": issue.project_name,
            "department": (getattr(issue, "org_department_name", None)
                           or issue.department_name),
            "office": None,
            "requested_by": issue.issued_to_name,
            "requested_by_code": None,
        },
        "ship_to": {
            "name": (ship_wh.name if ship_wh else
                     (last.to_warehouse_name if last else None)
                     or getattr(issue, "destination_warehouse_name", None)
                     or issue.issued_to_name),
            "address": ((last.delivery_address if last else None)
                        or (ship_wh.address if ship_wh else None)),
            "contact_person": (last.contact_person if last else None) or issue.issued_to_name,
            "contact_phone": last.contact_phone if last else None,
        },
        "consignment_nos": [d.dispatch_no for d in dispatches],
        "acknowledged_at": last_ack,
        "lines": out_lines,
        "total_quantity": sum((r["quantity"] for r in out_lines), ZERO),
        "subtotal": subtotal,
        "gst_total": tax_total,
        "grand_total": subtotal + tax_total,
        "unpriced_lines": sum(1 for r in out_lines if r["price_source"] == "NONE"),
    }


# ---------------------------------------------------------------------------
# PDF — the house style of every other PDF this system sends.
# ---------------------------------------------------------------------------

def _t(value) -> str:
    if value is None or value == "":
        return "-"
    return (str(value).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _qty(value: Decimal) -> str:
    text = f"{value:,.3f}".rstrip("0").rstrip(".")
    return text or "0"


def _amt(value: Decimal) -> str:
    return f"{_d(value):,.2f}"


def invoice_pdf(inv: dict) -> bytes:
    """The invoice in the house style of every other PDF this system sends — the
    letterhead, the colour sweep, the title band and the page footer of
    `procurement/vendor_documents.py` — over the invoice's own content."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    from app.modules.procurement import vendor_documents as house
    from app.platform.mail import template

    seller, bill, ship = inv["seller"], inv["bill_to"], inv["ship_to"]
    company = template.Company.of({
        "name": seller.get("trade_name") or seller.get("name"),
        "legal_name": seller.get("name"),
        "address": seller.get("address"),
        "phone": seller.get("phone"),
        "email": seller.get("email"),
    })

    stream = BytesIO()
    doc = SimpleDocTemplate(stream, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm,
                            topMargin=14 * mm, bottomMargin=18 * mm,
                            title=inv["invoice_no"])
    width = 178 * mm
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle("InvTitle", parent=styles["Heading1"],
                                 fontName="Helvetica-Bold", fontSize=17, leading=20,
                                 textColor=house.INK, spaceAfter=2)
    muted = ParagraphStyle("InvMuted", parent=styles["BodyText"], fontSize=8, leading=10,
                           textColor=house.MUTED)
    label = ParagraphStyle("InvLabel", parent=muted, fontName="Helvetica-Bold",
                           fontSize=7, leading=9)
    section = ParagraphStyle("InvSection", parent=label, fontSize=8,
                             textColor=house.INK, spaceAfter=5)
    cell = ParagraphStyle("InvCell", parent=styles["BodyText"], fontSize=7, leading=9,
                          textColor=house.INK)
    cell_bold = ParagraphStyle("InvCellBold", parent=cell, fontName="Helvetica-Bold")
    head_cell = ParagraphStyle("InvHead", parent=cell, fontName="Helvetica-Bold",
                               textColor=colors.white)
    padded = [("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
              ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
              ("VALIGN", (0, 0), (-1, -1), "TOP")]

    story = house._header(company)

    # The title band, as on the PO and RFQ copies.
    status = "Full" if inv["acknowledgement_status"] == "FULL" else "Partial"
    band_left = [Paragraph("GOODS ACKNOWLEDGED", muted),
                 Paragraph("INVOICE", title_style),
                 Paragraph(_t(inv["invoice_no"]), ParagraphStyle(
                     "InvNo", parent=cell, fontSize=8, textColor=house.BRAND,
                     fontName="Courier-Bold"))]
    band_right = Paragraph(
        f"Invoice date {_t(inv['invoice_date'])}<br/>Acknowledgement: {status}",
        ParagraphStyle("InvBandRight", parent=muted, alignment=2, leading=12))
    band = Table([[band_left, band_right]], colWidths=[122 * mm, 56 * mm])
    band.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), house.PANEL), ("BOX", (0, 0), (-1, -1), 0.5, house.LINE),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 12),
        ("RIGHTPADDING", (0, 0), (-1, -1), 12), ("TOPPADDING", (0, 0), (-1, -1), 10),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
    ]))
    story += [band, Spacer(1, 5 * mm)]

    def party(heading: str, pairs: list[tuple[str, object]]) -> list:
        out = [Paragraph(heading.upper(), label)]
        for name, value in pairs:
            if value not in (None, ""):
                out.append(Paragraph(f"<b>{_t(name)}:</b> {_t(value)}" if name else _t(value),
                                     cell))
        return out

    requested = " ".join(filter(None, (
        bill.get("requested_by"),
        f"({bill['requested_by_code']})" if bill.get("requested_by_code") else None))) or None
    parties = Table([[
        party("Seller", [("", seller.get("name")), ("", seller.get("address")),
                         ("GSTIN", seller.get("gstin")), ("Phone", seller.get("phone")),
                         ("Email", seller.get("email")),
                         ("Dispatched from", seller.get("dispatched_from")),
                         ("", seller.get("dispatched_from_address"))]),
        party("Bill to", [("", bill.get("name")), ("GSTIN", bill.get("gstin")),
                          ("Project", bill.get("project")),
                          ("Department", bill.get("department")),
                          ("Office", bill.get("office")),
                          ("Issued to" if inv.get("document_kind") == "ISSUE"
                           else "Requested by", requested)]),
        party("Ship to", [("", ship.get("name")), ("", ship.get("address")),
                          ("Contact", ship.get("contact_person")),
                          ("Phone", ship.get("contact_phone"))]),
    ]], colWidths=[width / 3] * 3)
    parties.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.5, house.LINE),
                                 ("LINEAFTER", (0, 0), (1, 0), 0.5, house.LINE), *padded]))
    story += [parties, Spacer(1, 5 * mm)]

    doc_word = "Issue" if inv.get("document_kind") == "ISSUE" else "Indent"
    facts = [(f"{doc_word} no", inv["indent_no"]), (f"{doc_word} date", inv.get("indent_date")),
             ("Consignment(s)", ", ".join(inv.get("consignment_nos") or []) or None)]
    fact_rows = [[Paragraph(name.upper(), label), Paragraph(_t(value), cell_bold)]
                 for name, value in facts if value not in (None, "")]
    if fact_rows:
        fact_table = Table(fact_rows, colWidths=[43 * mm, 135 * mm])
        fact_table.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.4, house.LINE),
                                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                        ("TOPPADDING", (0, 0), (-1, -1), 4),
                                        ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
        story += [Paragraph("DOCUMENT PARTICULARS", section), fact_table, Spacer(1, 5 * mm)]

    columns = ["#", "Item", "HSN", "Brand / Variant / Model", "Batch", "Qty", "Rate",
               "Taxable", "GST %", "GST", "Amount"]
    data = [[Paragraph(c, head_cell) for c in columns]]
    for r in inv["lines"]:
        combo = " / ".join(filter(None, (r.get("brand_name"), r.get("variant_name"),
                                         r.get("model_name"))))
        item = f"<b>{_t(r.get('item_code'))}</b><br/>{_t(r.get('item_name'))}"
        batch = _t(r.get("batch_no"))
        if r.get("expiry_date"):
            batch += f"<br/>Exp {_t(r['expiry_date'])}"
        data.append([
            Paragraph(_t(r["line_no"]), cell), Paragraph(item, cell),
            Paragraph(_t(r.get("hsn_code")), cell), Paragraph(_t(combo or None), cell),
            Paragraph(batch, cell),
            Paragraph(f"{_qty(r['quantity'])} {_t(r.get('uom_code')) if r.get('uom_code') else ''}",
                      cell),
            Paragraph(_amt(r["rate"]), cell),
            Paragraph(_amt(r["taxable_amount"]), cell), Paragraph(_qty(r["gst_rate"]), cell),
            Paragraph(_amt(r["gst_amount"]), cell), Paragraph(_amt(r["total_amount"]), cell),
        ])
    data.append([Paragraph(v, cell_bold) for v in (
        "", "TOTAL", "", "", "", _qty(inv["total_quantity"]), "",
        _amt(inv["subtotal"]), "", _amt(inv["gst_total"]), _amt(inv["grand_total"]))])
    fractions = [3, 22, 7, 14, 12, 9, 8, 10, 5, 8, 11]
    scale = width / sum(fractions)
    items = Table(data, repeatRows=1, colWidths=[f * scale for f in fractions])
    items.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), house.BRAND),
        ("GRID", (0, 0), (-1, -1), 0.35, house.LINE),
        ("BACKGROUND", (0, -1), (-1, -1), house.PANEL),
        ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    story += [Paragraph("LINE ITEMS", section), items, Spacer(1, 5 * mm)]

    totals = Table([
        [Paragraph("Taxable value", cell), Paragraph(_amt(inv["subtotal"]), cell)],
        [Paragraph("GST", cell), Paragraph(_amt(inv["gst_total"]), cell)],
        [Paragraph("GRAND TOTAL (INR)", ParagraphStyle(
            "InvGrandLabel", parent=cell_bold, textColor=colors.white)),
         Paragraph(_amt(inv["grand_total"]), ParagraphStyle(
             "InvGrand", parent=cell_bold, textColor=colors.white))],
    ], colWidths=[45 * mm, 35 * mm], hAlign="RIGHT")
    totals.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.35, house.LINE),
        ("BACKGROUND", (0, -1), (-1, -1), house.BRAND), *padded,
    ]))
    story += [totals, Spacer(1, 6 * mm),
              Paragraph("Computer-generated invoice for goods acknowledged as received. "
                        "Quantities are what the receiving site signed for; each row is "
                        "priced off its batch.", muted),
              Spacer(1, 12 * mm),
              Paragraph(f"For {_t(seller.get('name'))}<br/><br/><br/>Authorised signatory",
                        cell)]
    doc.build(story, onFirstPage=house._page_footer, onLaterPages=house._page_footer)
    return stream.getvalue()


def download_headers(inv: dict) -> dict:
    """`Content-Disposition` for the PDF, the number made safe as a file name."""
    safe = "".join(c if c.isalnum() or c in "-_" else "-" for c in inv["invoice_no"])
    return {"Content-Disposition": f'attachment; filename="{safe}.pdf"'}
