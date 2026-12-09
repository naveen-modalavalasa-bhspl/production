/**
 * Raise for a reporting position (2026-12-08) — the picker's rules, pure.
 *
 * The server serves the list (`/api/indents/options/raise-for`): the raiser's own
 * post first (depth 0), then every post in the reporting tree under it, breadth
 * first. Nothing here decides WHO may be picked — that is `raise_for.resolve` on the
 * save — it only searches, orders and words what was served.
 */
import type { RaiseForOption } from "../types";

/** Every word of the query must appear somewhere on the row. */
export function matchesRaiseFor(option: RaiseForOption, query: string): boolean {
  const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return true;
  const hay = [
    option.position_name, option.role_name, option.holder_name, option.holder_code,
    option.office_name, option.department_name, option.reports_to_position_name,
    option.delivery_point?.warehouse_name, option.delivery_point?.warehouse_code,
  ].filter(Boolean).join(" ").toLowerCase();
  return words.every((w) => hay.includes(w));
}

/** Self first, then nearest level first, then by name — the order a manager reads
 *  their own team in. */
export function sortRaiseFor(options: RaiseForOption[]): RaiseForOption[] {
  return [...options].sort((a, b) =>
    Number(b.is_self) - Number(a.is_self)
    || a.depth - b.depth
    || (a.position_name ?? "").localeCompare(b.position_name ?? ""));
}

export function filterRaiseFor(options: RaiseForOption[], query: string): RaiseForOption[] {
  return sortRaiseFor(options.filter((o) => matchesRaiseFor(o, query)));
}

/** "Direct report", "2 levels down" — the depth in words. */
export function depthLabel(depth: number): string {
  if (depth <= 0) return "You";
  if (depth === 1) return "Direct report";
  return `${depth} levels down`;
}

/** Who holds the post, in the sentence the picker shows under its name. */
export function holderLine(option: RaiseForOption): string {
  if (option.is_vacant) return "Vacant post";
  const code = option.holder_code ? ` · ${option.holder_code}` : "";
  return `${option.holder_name ?? "Unknown holder"}${code}`;
}

export function initials(name?: string | null): string {
  const parts = (name ?? "").trim().split(/\s+/).filter(Boolean);
  if (!parts.length) return "?";
  return (parts[0][0] + (parts.length > 1 ? parts[parts.length - 1][0] : "")).toUpperCase();
}

/**
 * Who may acknowledge the goods, stated before the press (decision 3a): the holder
 * and the raiser both — or the raiser alone while the post is vacant.
 */
export function receiverSentence(option: RaiseForOption): string {
  if (option.is_self) return "You will receive and acknowledge the goods.";
  if (option.is_vacant) {
    return "The post is vacant, so only you can acknowledge the goods when they arrive.";
  }
  return `${option.holder_name ?? "The holder"} or you can acknowledge the goods when they arrive.`;
}

/** "Raised by A for B (holder)" on a document that was raised for someone. */
export function raisedForPhrase(row: {
  raised_for_position_name?: string | null;
  raised_for_employee_name?: string | null;
}): string | null {
  if (!row.raised_for_position_name) return null;
  return row.raised_for_employee_name
    ? `${row.raised_for_position_name} · ${row.raised_for_employee_name}`
    : `${row.raised_for_position_name} · vacant`;
}

/**
 * The posts from the one raised for, up the reporting line, to the raiser's own —
 * e.g. Store Keeper → OE → You. Every one of them is passed over by the approval
 * (2026-12-09): the raiser outranks them and decided by raising it, so approval
 * starts at the level ABOVE the last entry. Empty when the line cannot be followed.
 */
export function lineToYou(options: RaiseForOption[], targetId: number): RaiseForOption[] {
  const byId = new Map(options.map((o) => [o.position_id, o]));
  const out: RaiseForOption[] = [];
  let at = byId.get(targetId);
  const seen = new Set<number>();
  while (at && !seen.has(at.position_id)) {
    seen.add(at.position_id);
    out.push(at);
    if (at.is_self) return out;
    at = at.reports_to_position_id != null ? byId.get(at.reports_to_position_id) : undefined;
  }
  return [];
}

/** The sentence under the route: how many levels are skipped, and where it goes. */
export function routeSentence(line: RaiseForOption[]): string {
  const between = Math.max(line.length - 2, 0);
  if (line.length < 2) return "Approval starts with the level above you.";
  return between === 0
    ? "It reports straight to you, so approval starts with the level above you."
    : `The ${between === 1 ? "level" : `${between} levels`} in between ${between === 1 ? "is" : "are"} not asked — you outrank ${between === 1 ? "it" : "them"} and decided by raising it. Approval starts with the level above you.`;
}

/** What the receiver line says for a post the raiser is also listed on. */
export function alsoHeldNote(option: RaiseForOption): string | null {
  return option.also_held_by_you
    ? "HCM also lists you on this post, so it counts as vacant: you receive the goods."
    : null;
}
