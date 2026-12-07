import { describe, expect, it } from "vitest";
import { copiedIssueLines } from "../issueCopy";

describe("copiedIssueLines", () => {
  it("keeps items, brands and quantities and drops the old shelf", () => {
    const [line] = copiedIssueLines([{
      id: 9, indent_item_id: 4, item_id: 7, item_code: "MED-1", item_name: "Paracetamol",
      brand_id: 2, brand_name: "Cipla", bin_id: 11, batch_id: 3, batch_no: "B1",
      requested_qty: 10, issued_qty: 8, serial_numbers: ["S1"], pack_hierarchy_id: 5,
    } as any]);
    expect(line).toMatchObject({ item_id: 7, brand_id: 2, brand_name: "Cipla",
      requested_qty: 8, issued_qty: 8, bin_id: null, batch_id: null, serial_numbers: [] });
    expect(line).not.toHaveProperty("id");
    expect(line).not.toHaveProperty("indent_item_id");
    expect(line).not.toHaveProperty("pack_hierarchy_id");
  });

  it("joins one item picked from two bays back into one line", () => {
    const lines = copiedIssueLines([
      { item_id: 7, requested_qty: 5, issued_qty: 5, bin_id: 1 } as any,
      { item_id: 7, requested_qty: 10, issued_qty: 10, bin_id: 2 } as any,
      { item_id: 7, brand_id: 3, requested_qty: 4, issued_qty: 4 } as any,
    ]);
    expect(lines.map((l) => [l.item_id, l.brand_id, l.requested_qty])).toEqual([
      [7, null, 15], [7, 3, 4]]);
  });

  it("falls back to the asked quantity when nothing was issued", () => {
    expect(copiedIssueLines([{ item_id: 1, requested_qty: 6, issued_qty: 0 } as any])[0]
      .requested_qty).toBe(6);
  });
});
