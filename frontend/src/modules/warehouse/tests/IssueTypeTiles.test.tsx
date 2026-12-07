import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { IssueTypeSelect } from "../components/IssueTypeTiles";

// The four kinds of material issue, chosen from one dropdown (2026-12-07).
describe("IssueTypeSelect", () => {
  it("shows the chosen issue type", () => {
    render(<IssueTypeSelect value="STO" onChange={vi.fn()} />);
    expect(screen.getAllByText(/Stock Transfer Order/).length).toBeGreaterThan(0);
  });

  it("is locked on a saved issue", () => {
    render(<IssueTypeSelect value="DIRECT" onChange={vi.fn()} disabled />);
    const trigger = screen.getByRole("button", { name: /Issue type/i });
    expect(trigger.hasAttribute("disabled") || trigger.getAttribute("data-disabled") === "true"
      || trigger.getAttribute("aria-disabled") === "true").toBe(true);
  });
});
