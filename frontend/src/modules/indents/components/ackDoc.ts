/**
 * Acknowledgement documents (2026-12-08) — the words and the arithmetic, pure.
 *
 * A receipt where the project's ladder has an INDENT_ACKNOWLEDGEMENT rung is no longer
 * one press: the receiver SUBMITS, every rung signs (quantities read-only), and then
 * the receiver CONFIRMS — only that press moves stock. With no ladder the press applies
 * at once, exactly as before. Every sentence a screen shows about one is decided here,
 * so the receiver's card, the approver's page and the list all say the same thing.
 */
import type { AckDoc, AckDocSummary, AckLadderStep } from "../types";

export const ACK_STATUS = {
  PENDING_APPROVAL: "PENDING_APPROVAL",
  RETURNED_FOR_CORRECTION: "RETURNED_FOR_CORRECTION",
  APPROVED: "APPROVED",
  CONFIRMED: "CONFIRMED",
  REJECTED: "REJECTED",
  WITHDRAWN: "WITHDRAWN",
} as const;

export type AckTone = "info" | "warn" | "ok" | "bad" | "neutral";

export interface AckStatusMeta {
  label: string;
  tone: AckTone;
  /** Short and loud: what state it is in. */
  headline: string;
}

export const ACK_STATUS_META: Record<string, AckStatusMeta> = {
  PENDING_APPROVAL: { label: "Awaiting approval", tone: "info", headline: "Sent for approval" },
  RETURNED_FOR_CORRECTION: { label: "Returned", tone: "warn", headline: "Returned to you" },
  APPROVED: { label: "Approved · confirm", tone: "ok", headline: "Approved — your confirmation is the last step" },
  CONFIRMED: { label: "Confirmed", tone: "ok", headline: "Confirmed and received" },
  REJECTED: { label: "Rejected", tone: "bad", headline: "Rejected" },
  WITHDRAWN: { label: "Withdrawn", tone: "neutral", headline: "Withdrawn" },
};

export function ackStatusMeta(status: string): AckStatusMeta {
  return ACK_STATUS_META[status]
    ?? { label: status.replace(/_/g, " ").toLowerCase(), tone: "neutral", headline: status };
}

/** Is it still holding the receipt (so the Acknowledge button must not show)? */
export function isOpenAck(ack?: Pick<AckDocSummary, "status"> | null): boolean {
  return Boolean(ack) && (
    ack!.status === ACK_STATUS.PENDING_APPROVAL
    || ack!.status === ACK_STATUS.RETURNED_FOR_CORRECTION
    || ack!.status === ACK_STATUS.APPROVED);
}

/** The headline for the person reading it: the receiver's own steps say "you", every
 * other reader is told whose move it is. */
export function ackHeadline(status: string, viewerIsSubmitter: boolean): string {
  if (viewerIsSubmitter) return ackStatusMeta(status).headline;
  if (status === ACK_STATUS.APPROVED) return "Approved — waiting for the receiver to confirm";
  if (status === ACK_STATUS.RETURNED_FOR_CORRECTION) return "Returned to the receiver";
  return ackStatusMeta(status).headline;
}

/**
 * The one sentence under the headline, for the person reading it. The receiver is
 * told what happens next and whether they have to do anything; anybody else is told
 * whose move it is.
 */
export function ackNextStep(ack: AckDocSummary, viewerIsSubmitter: boolean): string {
  const who = ack.current_approver_name || ack.current_stage_name || "the approver";
  switch (ack.status) {
    case ACK_STATUS.PENDING_APPROVAL:
      return viewerIsSubmitter
        ? `Waiting for ${who}. Nothing has entered stock yet — you will be asked to confirm once every level has approved.`
        : `Waiting for ${who}.`;
    case ACK_STATUS.RETURNED_FOR_CORRECTION:
      return viewerIsSubmitter
        ? `${ack.decided_by_name ?? "An approver"} sent it back${ack.decision_comments ? `: “${ack.decision_comments}”` : "."} Resubmit it as it is, or withdraw it to count again.`
        : `Returned to ${ack.submitted_by_name ?? "the receiver"} for correction.`;
    case ACK_STATUS.APPROVED:
      return viewerIsSubmitter
        ? "Every level has approved. Confirm to receive the goods into stock and close this acknowledgement."
        : `Approved. Waiting for ${ack.submitted_by_name ?? "the receiver"} to confirm.`;
    case ACK_STATUS.CONFIRMED:
      return `Received into stock${ack.confirmed_by_name ? ` by ${ack.confirmed_by_name}` : ""}.`;
    case ACK_STATUS.REJECTED:
      return `${ack.decided_by_name ?? "An approver"} rejected it${ack.decision_comments ? `: “${ack.decision_comments}”` : "."} Nothing entered stock; the goods can be acknowledged again.`;
    case ACK_STATUS.WITHDRAWN:
      return "Withdrawn. Nothing entered stock; the goods can be acknowledged again.";
    default:
      return "";
  }
}

/** How far up the ladder it is: rungs settled out of rungs that count. */
export function ladderProgress(steps: AckLadderStep[]): { done: number; total: number; pct: number } {
  const counted = steps.filter((s) => s.state !== "skipped");
  const done = counted.filter((s) => s.state === "done").length;
  const total = counted.length;
  return { done, total, pct: total === 0 ? 0 : Math.round((done / total) * 100) };
}

/**
 * The document as it will be after a press, for an optimistic update. Only the fields
 * the screen draws from are moved; the server's answer replaces it a moment later.
 */
export function optimisticAck<T extends AckDocSummary>(
  ack: T,
  action: "approve" | "reject" | "return" | "confirm" | "withdraw" | "resubmit",
  comments?: string,
): T {
  const base = { ...ack, can_confirm: false, can_withdraw: false, can_resubmit: false };
  const withAct = base as T & Partial<Pick<AckDoc, "can_approve" | "can_reject" | "can_return" | "ladder">>;
  if ("can_approve" in withAct) {
    withAct.can_approve = false; withAct.can_reject = false; withAct.can_return = false;
  }
  const ladder = (withAct.ladder ?? []) as AckLadderStep[];
  const currentIndex = ladder.findIndex((s) => s.state === "current");
  const moveLadder = (state: AckLadderStep["state"], advance: boolean) => {
    if (currentIndex < 0) return ladder;
    return ladder.map((step, i) => {
      if (i === currentIndex) return { ...step, state, comments: comments || step.comments };
      if (advance && i > currentIndex && ladder.slice(currentIndex + 1, i)
        .every((s) => s.state === "skipped") && step.state === "upcoming") {
        return { ...step, state: "current" };
      }
      return step;
    });
  };
  switch (action) {
    case "approve": {
      const next = moveLadder("done", true);
      const anyLeft = next.some((s) => s.state === "current");
      return { ...withAct, ladder: next,
        status: anyLeft ? ACK_STATUS.PENDING_APPROVAL : ACK_STATUS.APPROVED };
    }
    case "reject":
      return { ...withAct, ladder: moveLadder("rejected", false),
        status: ACK_STATUS.REJECTED, decision_comments: comments ?? null };
    case "return":
      return { ...withAct, ladder: moveLadder("returned", false),
        status: ACK_STATUS.RETURNED_FOR_CORRECTION, decision_comments: comments ?? null };
    case "confirm":
      return { ...withAct, status: ACK_STATUS.CONFIRMED, confirmed_at: new Date().toISOString() };
    case "withdraw":
      return { ...withAct, status: ACK_STATUS.WITHDRAWN };
    case "resubmit":
      return { ...withAct, status: ACK_STATUS.PENDING_APPROVAL };
  }
}

/** Accepted / rejected totals, worded for the summary chip. */
export function ackQuantities(ack: Pick<AckDocSummary, "accepted_qty" | "rejected_qty" | "total_lines">): string {
  const n = (v: number) => Number(v || 0).toLocaleString(undefined, { maximumFractionDigits: 3 });
  const parts = [`${n(ack.accepted_qty)} accepted`];
  if (Number(ack.rejected_qty) > 0) parts.push(`${n(ack.rejected_qty)} returned`);
  parts.push(`${ack.total_lines} item${ack.total_lines === 1 ? "" : "s"}`);
  return parts.join(" · ");
}
