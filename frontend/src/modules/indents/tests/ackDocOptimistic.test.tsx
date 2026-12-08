import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { AckDoc } from "../types";

vi.mock("@/shared/auth/AuthContext", () => ({
  useAuth: () => ({ me: { employee: { id: 50 }, active_position: { id: 5 } } }),
}));

const ackDoc = vi.fn();
const ackDocAct = vi.fn();
vi.mock("../api", async (importOriginal) => {
  const real = await importOriginal<typeof import("../api")>();
  return { ...real, indentApi: { ...real.indentApi, ackDoc: (...a: unknown[]) => ackDoc(...a),
    ackDocAct: (...a: unknown[]) => ackDocAct(...a) } };
});

import { AckDocStatusCard } from "../components/AckDocPanels";

const approved: AckDoc = {
  id: 7, ack_no: "ACK0007", indent_id: 3, indent_no: "IND0003", status: "APPROVED",
  total_lines: 1, accepted_qty: 4, rejected_qty: 0, created_at: "2026-12-08T10:00:00Z",
  submitted_by_id: 50, submitted_by_name: "Ravi",
  can_confirm: true, can_withdraw: true, can_resubmit: false,
  items: [], history: [], photo_count: 0, can_approve: false, can_reject: false, can_return: false,
  ladder: [{ sequence: 1, stage_name: "District Manager", approver_names: ["Sita"], state: "done" }],
};

function renderCard() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter><AckDocStatusCard summary={approved} /></MemoryRouter>
    </QueryClientProvider>,
  );
}

async function pressConfirm() {
  fireEvent.click(await screen.findByRole("button", { name: /Confirm acknowledgement/ }));
  const dialog = await screen.findByRole("dialog");
  fireEvent.click(within(dialog).getByRole("button", { name: /Confirm and receive/ }));
}

describe("the receiver's confirm press is optimistic", () => {
  beforeEach(() => { ackDoc.mockReset(); ackDocAct.mockReset(); });

  it("shows Confirmed before the server answers", async () => {
    ackDoc.mockResolvedValue(approved);
    let finish!: (v: AckDoc) => void;
    ackDocAct.mockReturnValue(new Promise<AckDoc>((r) => { finish = r; }));
    renderCard();
    await pressConfirm();
    await waitFor(() => expect(screen.getByText("Confirmed and received")).toBeInTheDocument());
    expect(ackDocAct).toHaveBeenCalledWith(7, "confirm", undefined);
    finish({ ...approved, status: "CONFIRMED", can_confirm: false, can_withdraw: false });
  });

  it("puts the card back when the server refuses", async () => {
    ackDoc.mockResolvedValue(approved);
    ackDocAct.mockRejectedValue(new Error("Stock moved under you"));
    renderCard();
    await pressConfirm();
    await waitFor(() => expect(screen.getAllByText(/Stock moved under you/).length).toBeGreaterThan(0));
    expect(screen.getByText("Approved — your confirmation is the last step")).toBeInTheDocument();
  });
});
