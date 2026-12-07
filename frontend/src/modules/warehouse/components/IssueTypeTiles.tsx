import { ArrowLeftRight, ClipboardList, PackageOpen, Truck } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { Select } from "@/shared/components";

/**
 * What a material issue SERVES, chosen from a dropdown (2026-10-29; tiles until 2026-12-07).
 *
 * The backend still knows two issue types — INDENT_BASED and DIRECT — and that is
 * right: an STR is an indent underneath, and an STO's issue carries no indent. The four
 * are how the floor tells them apart, and each one changes what the form asks for:
 *
 *   INDENT  a project / department indent   → the indent picker, regular indents only
 *   STR     a Stock Transfer Request        → the indent picker, STRs only
 *   STO     a direct Stock Transfer Order   → the STO number; destination frozen on it
 *   DIRECT  nothing behind it               → destination and issued-to are required
 */
export type IssueMode = "INDENT" | "STR" | "STO" | "DIRECT";

const MODES: { mode: IssueMode; title: string; caption: string; icon: LucideIcon; tone: string }[] = [
  { mode: "STR", title: "Stock Transfer Request", caption: "Serve an approved STR",
    icon: ArrowLeftRight, tone: "text-info bg-info-bg" },
  { mode: "STO", title: "Stock Transfer Order", caption: "Execute a direct STO",
    icon: Truck, tone: "text-brand bg-brand/10" },
  { mode: "INDENT", title: "Indent", caption: "Project or department indent",
    icon: ClipboardList, tone: "text-ok bg-ok-bg" },
  { mode: "DIRECT", title: "Direct issue", caption: "Ad-hoc, nothing behind it",
    icon: PackageOpen, tone: "text-warn bg-warn-bg" },
];

export const ISSUE_MODE_LABEL: Record<IssueMode, string> = {
  STR: "Stock Transfer Request (STR)",
  STO: "Stock Transfer Order (STO)",
  INDENT: "Indent",
  DIRECT: "Direct issue",
};

/** The issue type as a plain dropdown (2026-12-07; was four tiles). Each option
 *  carries its caption so the choice still says what it changes on the form. */
export function IssueTypeSelect({ value, onChange, disabled }: {
  value: IssueMode;
  onChange: (mode: IssueMode) => void;
  /** A saved document's type is what it IS — shown, never changed. */
  disabled?: boolean;
}) {
  return (
    <div className="max-w-md">
      <Select
        ariaLabel="Issue type"
        value={value}
        isDisabled={disabled}
        searchable={false}
        options={MODES.map(({ mode, title, caption }) => ({
          value: mode, label: `${title} — ${caption}`,
        }))}
        onChange={(next) => { if (!disabled && next) onChange(next as IssueMode); }}
      />
    </div>
  );
}
