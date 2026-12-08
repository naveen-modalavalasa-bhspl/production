import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it } from "vitest";
import {
  depthLabel, filterRaiseFor, holderLine, initials, raisedForPhrase, receiverSentence,
} from "../components/raiseFor";
import { RaiseForPicker } from "../components/RaiseForPicker";
import type { RaiseForOption } from "../types";

const opt = (patch: Partial<RaiseForOption>): RaiseForOption => ({
  position_id: 1, position_name: "Post", is_self: false, is_vacant: false, depth: 1,
  ...patch,
});

const team: RaiseForOption[] = [
  opt({ position_id: 30, position_name: "OE Badangi", holder_name: "Ravi Kumar", depth: 2,
        delivery_point: { warehouse_id: 9, warehouse_name: "Badangi LIP" } }),
  opt({ position_id: 10, position_name: "District Manager Vizag", is_self: true, depth: 0,
        holder_name: "Me Myself" }),
  opt({ position_id: 20, position_name: "OE Anakapalli", is_vacant: true, depth: 1 }),
];

describe("raise for: the picker's rules", () => {
  it("puts the raiser first, then the nearest level", () => {
    expect(filterRaiseFor(team, "").map((o) => o.position_id)).toEqual([10, 20, 30]);
  });

  it("searches post, person and delivery point, every word", () => {
    expect(filterRaiseFor(team, "ravi").map((o) => o.position_id)).toEqual([30]);
    expect(filterRaiseFor(team, "badangi lip").map((o) => o.position_id)).toEqual([30]);
    expect(filterRaiseFor(team, "oe nowhere")).toEqual([]);
  });

  it("words depth, holder and initials", () => {
    expect(depthLabel(0)).toBe("You");
    expect(depthLabel(1)).toBe("Direct report");
    expect(depthLabel(3)).toBe("3 levels down");
    expect(holderLine(team[2])).toBe("Vacant post");
    expect(holderLine(opt({ holder_name: "A B", holder_code: "E12" }))).toBe("A B · E12");
    expect(initials("ravi kumar reddy")).toBe("RR");
    expect(initials(null)).toBe("?");
  });

  it("says who can acknowledge: both, or only the raiser while the post is vacant", () => {
    expect(receiverSentence(team[0])).toMatch(/Ravi Kumar or you/);
    expect(receiverSentence(team[2])).toMatch(/vacant, so only you/);
    expect(receiverSentence(team[1])).toMatch(/You will receive/);
  });

  it("phrases a raised-for document", () => {
    expect(raisedForPhrase({})).toBeNull();
    expect(raisedForPhrase({ raised_for_position_name: "OE X" })).toBe("OE X · vacant");
    expect(raisedForPhrase({ raised_for_position_name: "OE X", raised_for_employee_name: "Ravi" }))
      .toBe("OE X · Ravi");
  });
});

function Harness() {
  const [value, setValue] = useState<number | null>(null);
  return (
    <>
      <RaiseForPicker options={team} value={value} onChange={setValue} />
      <output data-testid="value">{String(value)}</output>
    </>
  );
}

describe("RaiseForPicker", () => {
  it("opens on the raiser's own post and picks a reportee by keyboard", () => {
    render(<Harness />);
    const field = screen.getByRole("button", { name: "Raise this indent for" });
    expect(field).toHaveTextContent("District Manager Vizag");
    fireEvent.click(field);
    const search = screen.getByRole("textbox", { name: "Search positions" });
    fireEvent.change(search, { target: { value: "badangi" } });
    fireEvent.keyDown(search, { key: "Enter" });
    expect(screen.getByTestId("value")).toHaveTextContent("30");
    expect(field).toHaveTextContent("OE Badangi");
    expect(field).toHaveTextContent("On behalf");
  });

  it("flags a vacant post and says only the raiser can acknowledge", () => {
    render(<Harness />);
    fireEvent.click(screen.getByRole("button", { name: "Raise this indent for" }));
    fireEvent.click(screen.getByRole("option", { name: /OE Anakapalli/ }));
    expect(screen.getByTestId("value")).toHaveTextContent("20");
    expect(screen.getByText(/only you can acknowledge/)).toBeInTheDocument();
  });

  it("picking yourself again clears the target", () => {
    render(<Harness />);
    fireEvent.click(screen.getByRole("button", { name: "Raise this indent for" }));
    fireEvent.click(screen.getByRole("option", { name: /OE Badangi/ }));
    fireEvent.click(screen.getByRole("button", { name: "Raise this indent for" }));
    fireEvent.click(screen.getByRole("option", { name: /District Manager Vizag/ }));
    expect(screen.getByTestId("value")).toHaveTextContent("null");
  });
});
