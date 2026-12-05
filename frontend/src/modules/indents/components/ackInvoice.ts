import type { Acknowledgement } from "../types";

/** Pure helpers for the acknowledged-goods invoice (2026-12-05). */

/** Something on the indent has been signed for — in part or in full — so there is
 *  something to bill. Mirrors the server's refusal in `ack_invoice.build_invoice`. */
export function hasAcknowledgedGoods(row: Pick<Acknowledgement, "lines">): boolean {
  return row.lines.some((line) => Number(line.received_quantity ?? 0) > 0);
}

export function comboText(line: {
  brand_name?: string | null; variant_name?: string | null; model_name?: string | null;
}): string {
  return [line.brand_name, line.variant_name, line.model_name].filter(Boolean).join(" / ");
}

export function money(value: number | string | null | undefined): string {
  return Number(value ?? 0).toLocaleString("en-IN", {
    minimumFractionDigits: 2, maximumFractionDigits: 2,
  });
}

export function qty(value: number | string | null | undefined): string {
  return Number(value ?? 0).toLocaleString("en-IN", { maximumFractionDigits: 3 });
}

/** The invoice number as a safe file name — the same rule the server's header uses. */
export function invoiceFileName(invoiceNo: string): string {
  return `${invoiceNo.replace(/[^A-Za-z0-9_-]/g, "-")}.pdf`;
}
