import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { alsoHeldNote, lineToYou, routeSentence } from "../components/raiseFor";
import { OnBehalfRoute } from "../components/OnBehalfRoute";
import type { RaiseForOption } from "../types";

const opt = (patch: Partial<RaiseForOption>): RaiseForOption => ({
  position_id: 1, position_name: "Post", is_self: false, is_vacant: false, depth: 1,
  ...patch,
});

// DM → OE → Store Keeper LIP: the DM raises for the store keeper.
const team: RaiseForOption[] = [
  opt({ position_id: 10, position_name: "DM Hindupur", is_self: true, depth: 0 }),
  opt({ position_id: 20, position_name: "OE Dharmavaram", reports_to_position_id: 10,
        holder_name: "Sita" }),
  opt({ position_id: 30, position_name: "Store Keeper LIP Dharmavaram-2", depth: 2,
        reports_to_position_id: 20, holder_name: "A Anil Kumar" }),
];

describe("on behalf: the approval route", () => {
  it("walks from the post up to you", () => {
    expect(lineToYou(team, 30).map((o) => o.position_id)).toEqual([30, 20, 10]);
    expect(lineToYou(team, 20).map((o) => o.position_id)).toEqual([20, 10]);
  });

  it("gives nothing when the post is not under you", () => {
    expect(lineToYou([opt({ position_id: 5 })], 5)).toEqual([]);
  });

  it("says how many levels are not asked", () => {
    expect(routeSentence(lineToYou(team, 20))).toMatch(/reports straight to you/);
    expect(routeSentence(lineToYou(team, 30))).toMatch(/level in between is not asked/);
  });

  it("names a post HCM also lists you on", () => {
    expect(alsoHeldNote(opt({ also_held_by_you: true }))).toMatch(/you receive the goods/);
    expect(alsoHeldNote(opt({}))).toBeNull();
  });

  it("draws the post, the level not asked and you, top down", () => {
    render(<OnBehalfRoute options={team} targetId={30} />);
    expect(screen.getByText("Starts with the level above you")).toBeTruthy();
    const names = screen.getAllByRole("listitem").map((li) => li.textContent ?? "");
    expect(names[0]).toMatch(/DM Hindupur/);
    expect(names[1]).toMatch(/Not asked.*OE Dharmavaram/);
    expect(names[2]).toMatch(/Raised for.*Store Keeper LIP/);
  });
});
