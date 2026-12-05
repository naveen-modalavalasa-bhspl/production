import { describe, expect, it } from "vitest";
import {
  comboText, hasAcknowledgedGoods, invoiceFileName, money, qty,
} from "../components/ackInvoice";

describe("acknowledged-goods invoice helpers", () => {
  it("offers the invoice only once something is signed for", () => {
    expect(hasAcknowledgedGoods({ lines: [] })).toBe(false);
    expect(hasAcknowledgedGoods({ lines: [{ received_quantity: 0 }] as any })).toBe(false);
    // Partial counts: one line of two signed for is enough to bill.
    expect(hasAcknowledgedGoods({
      lines: [{ received_quantity: 0 }, { received_quantity: 4 }] as any,
    })).toBe(true);
  });

  it("names the brand / variant / model and skips blanks", () => {
    expect(comboText({ brand_name: "Cipla", model_name: "X1" })).toBe("Cipla / X1");
    expect(comboText({})).toBe("");
  });

  it("formats figures and makes a safe file name", () => {
    expect(money(1234.5)).toBe("1,234.50");
    expect(qty("12.500")).toBe("12.5");
    expect(invoiceFileName("INV-BHS/104/2026-27/IND0042")).toBe("INV-BHS-104-2026-27-IND0042.pdf");
  });
});
