import type { IssueItemWrite } from "./types";

/**
 * Lines for a NEW material issue copied from another one (2026-12-07), or kept when a
 * direct issue's warehouse changes.
 *
 * What travels: the item, its brand / variant / model and the quantity. What does not:
 * the batch, the location, the codes, the packs and the indent line — all of those
 * describe the old shelf or the old document. Two picks of one item (the same item
 * split over two bays) become ONE line again, their quantities added, because the
 * new issue's splits are the storekeeper's to make at the new shelf.
 */
type SourceLine = Partial<IssueItemWrite> & {
  item_id: number;
  requested_qty?: number | string | null;
  issued_qty?: number | string | null;
  returned_qty?: number | string | null;
};

const n = (v: unknown) => {
  const x = Number(v ?? 0);
  return Number.isFinite(x) ? x : 0;
};

export function copiedIssueLines(lines: SourceLine[]): IssueItemWrite[] {
  const out: IssueItemWrite[] = [];
  const byKey = new Map<string, IssueItemWrite>();
  for (const line of lines) {
    if (!line.item_id) {
      out.push({ ...line, item_id: 0, requested_qty: n(line.requested_qty) } as IssueItemWrite);
      continue;
    }
    // What the source actually gave, else what it asked for.
    const qty = n(line.issued_qty) - n(line.returned_qty) > 0
      ? n(line.issued_qty) - n(line.returned_qty) : n(line.requested_qty);
    const key = [line.item_id, line.brand_id ?? 0, line.variant_id ?? 0, line.model_id ?? 0].join(":");
    const seen = byKey.get(key);
    if (seen) {
      seen.requested_qty = round3(seen.requested_qty + qty);
      seen.issued_qty = round3((seen.issued_qty ?? 0) + qty);
      continue;
    }
    const fresh: IssueItemWrite = {
      item_id: line.item_id,
      item_code: line.item_code ?? null,
      item_name: line.item_name ?? null,
      qty_decimals: line.qty_decimals ?? null,
      is_serial_tracked: line.is_serial_tracked,
      is_imei_tracked: line.is_imei_tracked,
      is_batch_tracked: line.is_batch_tracked,
      unit_mode: line.unit_mode ?? null,
      tracking_type: line.tracking_type ?? null,
      brand_id: line.brand_id ?? null,
      brand_name: line.brand_name ?? null,
      variant_id: line.variant_id ?? null,
      variant_name: line.variant_name ?? null,
      model_id: line.model_id ?? null,
      model_name: line.model_name ?? null,
      bin_id: null,
      batch_id: null,
      requested_qty: qty,
      issued_qty: qty,
      rate: null,
      remarks: null,
      serial_numbers: [],
    };
    byKey.set(key, fresh);
    out.push(fresh);
  }
  return out;
}

const round3 = (v: number) => Math.round(v * 1000) / 1000;
