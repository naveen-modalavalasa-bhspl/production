import { describe, expect, it } from "vitest";
import {
  ackHeadline, ackNextStep, ackQuantities, ackStatusMeta, isOpenAck, ladderProgress, optimisticAck,
} from "../components/ackDoc";
import type { AckDoc, AckLadderStep } from "../types";

const step = (sequence: number, state: string, name = `L${sequence}`): AckLadderStep => ({
  sequence, stage_name: name, approver_names: [], state,
});

const doc = (patch: Partial<AckDoc> = {}): AckDoc => ({
  id: 7, ack_no: "ACK0007", indent_id: 3, indent_no: "IND0003", status: "PENDING_APPROVAL",
  total_lines: 2, accepted_qty: 9, rejected_qty: 1, created_at: "2026-12-08T10:00:00Z",
  submitted_by_id: 50, submitted_by_name: "Ravi", current_approver_name: "Sita",
  can_confirm: false, can_withdraw: true, can_resubmit: false,
  items: [], history: [], photo_count: 0,
  ladder: [step(1, "skipped"), step(2, "current"), step(3, "upcoming")],
  can_approve: true, can_reject: true, can_return: true,
  ...patch,
});

describe("acknowledgement documents: what is open", () => {
  it("holds the receipt while pending, returned or approved-awaiting-confirm", () => {
    for (const s of ["PENDING_APPROVAL", "RETURNED_FOR_CORRECTION", "APPROVED"]) {
      expect(isOpenAck({ status: s })).toBe(true);
    }
    for (const s of ["CONFIRMED", "REJECTED", "WITHDRAWN"]) {
      expect(isOpenAck({ status: s })).toBe(false);
    }
    expect(isOpenAck(null)).toBe(false);
  });

  it("tells the receiver nothing has moved yet, and to confirm once approved", () => {
    expect(ackNextStep(doc(), true)).toMatch(/Waiting for Sita\. Nothing has entered stock/);
    expect(ackNextStep(doc({ status: "APPROVED" }), true)).toMatch(/Confirm to receive/);
    expect(ackNextStep(doc({ status: "APPROVED" }), false)).toMatch(/Waiting for Ravi to confirm/);
    expect(ackStatusMeta("APPROVED").tone).toBe("ok");
    expect(ackStatusMeta("SOMETHING_NEW").label).toBe("something new");
  });

  it("counts progress over the rungs that count", () => {
    expect(ladderProgress([step(1, "skipped"), step(2, "done"), step(3, "current")]))
      .toEqual({ done: 1, total: 2, pct: 50 });
    expect(ladderProgress([])).toEqual({ done: 0, total: 0, pct: 0 });
  });

  it("words the quantities", () => {
    expect(ackQuantities(doc())).toBe("9 accepted · 1 returned · 2 items");
    expect(ackQuantities(doc({ rejected_qty: 0, total_lines: 1 }))).toBe("9 accepted · 1 item");
  });
});

describe("optimistic presses", () => {
  it("approve moves the current rung to done and the next upcoming to current", () => {
    const next = optimisticAck(doc(), "approve");
    expect(next.ladder.map((s) => s.state)).toEqual(["skipped", "done", "current"]);
    expect(next.status).toBe("PENDING_APPROVAL");
    expect(next.can_approve).toBe(false);
  });

  it("approving the last rung lands on APPROVED, awaiting the receiver", () => {
    const next = optimisticAck(doc({ ladder: [step(1, "done"), step(2, "current")] }), "approve");
    expect(next.status).toBe("APPROVED");
  });

  it("return and reject carry the reason; confirm and withdraw end it", () => {
    const back = optimisticAck(doc(), "return", "photo blurred");
    expect(back.status).toBe("RETURNED_FOR_CORRECTION");
    expect(back.ladder[1].state).toBe("returned");
    expect(back.decision_comments).toBe("photo blurred");
    expect(optimisticAck(doc(), "reject", "wrong").status).toBe("REJECTED");
    expect(optimisticAck(doc({ status: "APPROVED" }), "confirm").status).toBe("CONFIRMED");
    expect(optimisticAck(doc(), "withdraw").status).toBe("WITHDRAWN");
    expect(optimisticAck(doc(), "withdraw").can_withdraw).toBe(false);
  });
});

describe("ackHeadline", () => {
  it("speaks to the receiver as you, and tells anybody else whose move it is", () => {
    expect(ackHeadline("APPROVED", true)).toMatch(/your confirmation/);
    expect(ackHeadline("APPROVED", false)).toBe("Approved — waiting for the receiver to confirm");
    expect(ackHeadline("RETURNED_FOR_CORRECTION", false)).toBe("Returned to the receiver");
    expect(ackHeadline("CONFIRMED", false)).toBe(ackHeadline("CONFIRMED", true));
  });
});
