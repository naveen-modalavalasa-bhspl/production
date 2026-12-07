"""GRN prices and the invoice for acknowledged goods (2026-12-05).

- A GRN line the purchase order names is priced BY the order, whatever the client
  sent; a hand-added line for an item on the order takes that line's price; a line no
  order prices must carry one, or the save is refused. A gate entry is a head count
  and is not asked.
- The invoice is refused until something on the indent is signed for, bills exactly
  the acknowledged quantity, splits it by brand and batch over the issue lines that
  served it, prices every row off the batch, and needs `indent.invoice`.
"""
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.shared.models.base import utcnow
from app.modules.indents.models import Indent, IndentItem
from app.modules.procurement.models import POItem, PurchaseOrder
from app.modules.warehouse import ack_invoice
from app.modules.warehouse import models as m
from app.modules.warehouse.enums import RECEIPT_CREATE, RECEIPT_VIEW
from app.platform.rbac.permissions import INDENT_INVOICE, INDENT_VIEW
from app.shared.enums import POStatus
from app.shared.models.master import HsnCode, Item, Vendor
from app.shared.models.warehouse import Warehouse

pytestmark = pytest.mark.asyncio


async def _world(db):
    wh = Warehouse(code="WH1", name="Main store", warehouse_type="MAIN",
                   address="Plot 1, Vijayawada", is_bin_managed=False, is_active=True)
    hsn = HsnCode(code="3004", description="Medicaments", gst_rate=12, is_active=True)
    db.add_all([wh, hsn])
    await db.flush()
    item = Item(code="MED-GEN-0001", name="Paracetamol", uom_code="TAB",
                hsn_id=hsn.id, hsn_code="3004", purchase_price=Decimal("0.90"),
                is_active=True)
    other = Item(code="MED-GEN-0002", name="Cetirizine", uom_code="TAB", is_active=True)
    vendor = Vendor(code="V-1", name="Acme Pharma", is_active=True)
    db.add_all([item, other, vendor])
    await db.commit()
    return wh, item, other, vendor


async def _po(db, vendor, item, *, rate):
    po = PurchaseOrder(po_no="PO/2026/0001", vendor_id=vendor.id, vendor_name=vendor.name,
                       status=POStatus.SENT_TO_VENDOR.value)
    db.add(po)
    await db.flush()
    line = POItem(po_id=po.id, item_id=item.id, item_code=item.code, item_name=item.name,
                  uom_code="TAB", quantity=100, rate=rate, amount=rate * 100)
    db.add(line)
    await db.commit()
    return po, line


# --- GRN price -------------------------------------------------------------------

async def test_a_grn_line_with_no_order_must_be_priced(db, client, make_user, login):
    wh, item, _, _ = await _world(db)
    await make_user(username="store", permissions=[RECEIPT_CREATE, RECEIPT_VIEW])
    headers = await login("store", "pw")
    body = {"receipt_type": "PURCHASE", "grn_date": "2026-12-05", "warehouse_id": wh.id,
            "items": [{"item_id": item.id, "received_qty": 5, "rate": None}]}

    refused = await client.post("/api/warehouse/receipts", json=body, headers=headers)
    assert refused.status_code == 422, refused.text
    assert "price" in refused.text and "rate" in refused.text

    body["items"][0]["rate"] = 2.5
    saved = await client.post("/api/warehouse/receipts", json=body, headers=headers)
    assert saved.status_code == 201, saved.text
    assert Decimal(str(saved.json()["items"][0]["rate"])) == Decimal("2.5")


async def test_a_gate_entry_is_not_asked_for_a_price(db, client, make_user, login):
    wh, item, _, _ = await _world(db)
    await make_user(username="store", permissions=[RECEIPT_CREATE, RECEIPT_VIEW])
    headers = await login("store", "pw")
    r = await client.post("/api/warehouse/receipts", json={
        "receipt_type": "GATE_ENTRY", "grn_date": "2026-12-05", "warehouse_id": wh.id,
        "items": [{"item_id": item.id, "received_qty": 5}]}, headers=headers)
    assert r.status_code == 201, r.text


async def test_po_lines_take_the_orders_price_whatever_is_sent(db, client, make_user, login):
    wh, item, _, vendor = await _world(db)
    po, line = await _po(db, vendor, item, rate=Decimal("1.25"))
    await make_user(username="store", permissions=[RECEIPT_CREATE, RECEIPT_VIEW])
    headers = await login("store", "pw")

    # One line names the PO line with the wrong rate; nothing else is priced.
    r = await client.post("/api/warehouse/receipts", json={
        "receipt_type": "PURCHASE", "grn_date": "2026-12-05", "warehouse_id": wh.id,
        "po_id": po.id, "vendor_id": vendor.id,
        "items": [{"item_id": item.id, "po_item_id": line.id, "ordered_qty": 100,
                   "received_qty": 10, "rate": 99}]}, headers=headers)
    assert r.status_code == 201, r.text
    saved = r.json()["items"][0]
    assert Decimal(str(saved["rate"])) == Decimal("1.25")
    assert Decimal(str(saved["amount"])) == Decimal("12.50")


async def test_a_hand_added_line_for_an_ordered_item_is_priced_by_the_order(
        db, client, make_user, login):
    wh, item, _, vendor = await _world(db)
    po, _ = await _po(db, vendor, item, rate=Decimal("1.25"))
    await make_user(username="store", permissions=[RECEIPT_CREATE, RECEIPT_VIEW])
    headers = await login("store", "pw")
    r = await client.post("/api/warehouse/receipts", json={
        "receipt_type": "PURCHASE", "grn_date": "2026-12-05", "warehouse_id": wh.id,
        "po_id": po.id, "vendor_id": vendor.id,
        "items": [{"item_id": item.id, "received_qty": 10}]}, headers=headers)
    assert r.status_code == 201, r.text
    assert Decimal(str(r.json()["items"][0]["rate"])) == Decimal("1.25")


async def test_an_item_the_order_does_not_name_still_needs_a_price(
        db, client, make_user, login):
    wh, item, other, vendor = await _world(db)
    po, _ = await _po(db, vendor, item, rate=Decimal("1.25"))
    await make_user(username="store", permissions=[RECEIPT_CREATE, RECEIPT_VIEW])
    headers = await login("store", "pw")
    r = await client.post("/api/warehouse/receipts", json={
        "receipt_type": "PURCHASE", "grn_date": "2026-12-05", "warehouse_id": wh.id,
        "po_id": po.id, "vendor_id": vendor.id,
        "items": [{"item_id": item.id, "received_qty": 10},
                  {"item_id": other.id, "received_qty": 3}]}, headers=headers)
    assert r.status_code == 422, r.text
    assert "MED-GEN-0002" in r.text


# --- Invoice ---------------------------------------------------------------------

async def _served_indent(db, wh, item, *, received):
    indent = Indent(indent_no="IND/0042", indent_type="REGULAR", indent_date=date(2026, 11, 20),
                    status="PARTIALLY_FULFILLED", project_name="104 MMU",
                    requested_by_name="A Kumar", warehouse_id=wh.id)
    db.add(indent)
    await db.flush()
    line = IndentItem(indent_id=indent.id, item_id=item.id, item_code=item.code,
                      item_name=item.name, uom_code="TAB", quantity=150,
                      approved_quantity=150, received_quantity=received)
    db.add(line)
    b1 = m.Batch(batch_no="B1", item_id=item.id, rate=Decimal("1.25"))
    b2 = m.Batch(batch_no="B7", item_id=item.id, rate=Decimal("1.40"))
    db.add_all([b1, b2])
    await db.flush()
    issue = m.MaterialIssue(issue_no="WHI0013", issue_date=date(2026, 11, 25),
                            warehouse_id=wh.id, indent_id=indent.id, indent_no=indent.indent_no,
                            status="ACKNOWLEDGED", is_stock_posted=True,
                            acknowledged_at=utcnow())
    db.add(issue)
    await db.flush()
    db.add_all([
        m.MaterialIssueLine(issue_id=issue.id, line_no=1, indent_item_id=line.id,
                            item_id=item.id, item_code=item.code, item_name=item.name,
                            batch_id=b1.id, batch_no="B1", requested_qty=100,
                            issued_qty=100, brand_id=1, brand_name="Cipla"),
        m.MaterialIssueLine(issue_id=issue.id, line_no=2, indent_item_id=line.id,
                            item_id=item.id, item_code=item.code, item_name=item.name,
                            batch_id=b2.id, batch_no="B7", requested_qty=50,
                            issued_qty=50, brand_id=2, brand_name="Sun Pharma"),
    ])
    await db.commit()
    return indent


async def test_no_invoice_before_anything_is_acknowledged(db):
    wh, item, _, _ = await _world(db)
    indent = await _served_indent(db, wh, item, received=0)
    with pytest.raises(Exception) as caught:
        await ack_invoice.build_invoice(db, indent.id)
    assert "acknowledged" in str(caught.value)


async def test_a_partial_acknowledgement_bills_what_was_signed_for_by_brand_and_batch(db):
    wh, item, _, _ = await _world(db)
    indent = await _served_indent(db, wh, item, received=120)

    inv = await ack_invoice.build_invoice(db, indent.id)
    assert inv["acknowledgement_status"] == "PARTIAL"
    rows = [(r["brand_name"], r["batch_no"], r["quantity"], r["rate"], r["price_source"])
            for r in inv["lines"]]
    # 120 signed for: 100 of the first pick, 20 of the second — never more.
    assert rows == [("Cipla", "B1", Decimal("100"), Decimal("1.25"), "BATCH"),
                    ("Sun Pharma", "B7", Decimal("20"), Decimal("1.40"), "BATCH")]
    assert inv["total_quantity"] == Decimal("120")
    assert inv["subtotal"] == Decimal("153.00")          # 125.00 + 28.00
    assert inv["gst_total"] == Decimal("18.36")          # 12% off the HSN code
    assert inv["grand_total"] == Decimal("171.36")
    assert inv["lines"][0]["hsn_code"] == "3004"


async def test_acknowledged_goods_with_no_issue_line_are_still_billed_at_item_price(db):
    wh, item, _, _ = await _world(db)
    indent = Indent(indent_no="IND/0043", indent_type="REGULAR", indent_date=date(2026, 11, 20),
                    status="CLOSED")
    db.add(indent)
    await db.flush()
    db.add(IndentItem(indent_id=indent.id, item_id=item.id, item_code=item.code,
                      item_name=item.name, quantity=5, approved_quantity=5,
                      received_quantity=5))
    await db.commit()

    inv = await ack_invoice.build_invoice(db, indent.id)
    assert inv["acknowledgement_status"] == "FULL"
    assert inv["lines"][0]["price_source"] == "ITEM"
    assert inv["lines"][0]["rate"] == Decimal("0.90")


async def test_the_invoice_needs_its_own_grant_and_downloads_a_pdf(
        db, client, make_user, login):
    wh, item, _, _ = await _world(db)
    indent = await _served_indent(db, wh, item, received=150)
    await make_user(employee_id=1, username="viewer", permissions=[INDENT_VIEW])
    await make_user(employee_id=2, username="accounts", permissions=[INDENT_INVOICE])

    viewer = await login("viewer", "pw")
    denied = await client.get(f"/api/warehouse/acknowledgements/{indent.id}/invoice",
                              headers=viewer)
    assert denied.status_code == 403

    accounts = await login("accounts", "pw")
    r = await client.get(f"/api/warehouse/acknowledgements/{indent.id}/invoice",
                         headers=accounts)
    assert r.status_code == 200, r.text
    assert r.json()["acknowledgement_status"] == "FULL"
    assert r.json()["invoice_no"] == "INV-IND/0042"

    pdf = await client.get(f"/api/warehouse/acknowledgements/{indent.id}/invoice.pdf",
                           headers=accounts)
    assert pdf.status_code == 200
    assert pdf.headers["content-type"] == "application/pdf"
    assert pdf.content.startswith(b"%PDF")
    assert 'filename="INV-IND-0042.pdf"' in pdf.headers["content-disposition"]


# --- Direct issue (no indent) ----------------------------------------------------

async def _direct_issue(db, wh, item, *, status="ACKNOWLEDGED", counted=None):
    from app.platform.settings.models import AuditLog

    b1 = m.Batch(batch_no="D1", item_id=item.id, rate=Decimal("2.00"))
    db.add(b1)
    await db.flush()
    issue = m.MaterialIssue(issue_no="WHI0099", issue_date=date(2026, 12, 1),
                            warehouse_id=wh.id, warehouse_name=wh.name,
                            department_name="Pharmacy", issued_to_name="R Rao",
                            status=status, is_stock_posted=True,
                            acknowledged_at=utcnow() if status == "ACKNOWLEDGED" else None)
    db.add(issue)
    await db.flush()
    line = m.MaterialIssueLine(issue_id=issue.id, line_no=1, item_id=item.id,
                               item_code=item.code, item_name=item.name, batch_id=b1.id,
                               batch_no="D1", requested_qty=10, issued_qty=10,
                               brand_id=1, brand_name="Cipla")
    db.add(line)
    await db.flush()
    if counted is not None:
        db.add(AuditLog(entity_type="out_issues", entity_id=issue.id, action="UPDATE",
                        changed_fields={"received": {"from": None,
                                                     "to": {str(line.id): counted}}}))
    await db.commit()
    return issue


async def test_a_direct_issue_bills_what_its_receiver_accepted(db):
    wh, item, _, _ = await _world(db)
    issue = await _direct_issue(db, wh, item, counted=7)

    inv = await ack_invoice.build_issue_invoice(db, issue.id)
    assert inv["document_kind"] == "ISSUE"
    assert inv["invoice_no"] == "INV-WHI0099"
    assert inv["acknowledgement_status"] == "PARTIAL"
    [row] = inv["lines"]
    assert (row["brand_name"], row["batch_no"], row["quantity"], row["rate"]) == \
        ("Cipla", "D1", Decimal("7"), Decimal("2.00"))
    assert inv["subtotal"] == Decimal("14.00")
    assert inv["gst_total"] == Decimal("1.68")
    assert inv["bill_to"]["requested_by"] == "R Rao"


async def test_a_direct_issue_signed_without_a_count_bills_what_was_sent(db):
    wh, item, _, _ = await _world(db)
    issue = await _direct_issue(db, wh, item)
    inv = await ack_invoice.build_issue_invoice(db, issue.id)
    assert inv["acknowledgement_status"] == "FULL"
    assert inv["total_quantity"] == Decimal("10")


async def test_no_invoice_for_a_direct_issue_not_yet_signed(db, client, make_user, login):
    wh, item, _, _ = await _world(db)
    issue = await _direct_issue(db, wh, item, status="DISPATCHED")
    await make_user(username="accounts", permissions=[INDENT_INVOICE])
    headers = await login("accounts", "pw")
    r = await client.get(
        f"/api/warehouse/acknowledgements/direct-issues/{issue.id}/invoice", headers=headers)
    assert r.status_code == 422 and "acknowledged" in r.text


async def test_the_direct_issue_invoice_needs_its_grant_and_downloads(
        db, client, make_user, login):
    wh, item, _, _ = await _world(db)
    issue = await _direct_issue(db, wh, item, counted=10)
    await make_user(employee_id=1, username="viewer", permissions=[INDENT_VIEW])
    await make_user(employee_id=2, username="accounts", permissions=[INDENT_INVOICE])
    base = f"/api/warehouse/acknowledgements/direct-issues/{issue.id}"
    viewer = await login("viewer", "pw")
    assert (await client.get(f"{base}/invoice", headers=viewer)).status_code == 403
    accounts = await login("accounts", "pw")
    pdf = await client.get(f"{base}/invoice.pdf", headers=accounts)
    assert pdf.status_code == 200, pdf.text
    assert pdf.content.startswith(b"%PDF")
    assert 'filename="INV-WHI0099.pdf"' in pdf.headers["content-disposition"]
