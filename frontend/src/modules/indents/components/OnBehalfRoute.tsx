/**
 * The approval route of an indent raised for a post below the raiser (2026-12-09),
 * drawn before it is saved: the post it is for, every level between, the raiser —
 * and an arrow to where approval actually begins. Answers "why is my OE not asked?"
 * before anybody has to ask it. Pure presentation over `lineToYou`/`routeSentence`.
 */
import { ArrowUp, CheckCircle2, MinusCircle, PackageCheck } from "lucide-react";
import type { RaiseForOption } from "../types";
import { lineToYou, routeSentence } from "./raiseFor";

type Step = { option: RaiseForOption; kind: "target" | "between" | "you" };

function stepsOf(line: RaiseForOption[]): Step[] {
  return line.map((option, i) => ({
    option,
    kind: i === 0 ? "target" : option.is_self ? "you" : "between",
  }));
}

const LOOK = {
  target: { icon: PackageCheck, dot: "bg-brand text-white", word: "Raised for", tone: "text-brand" },
  between: { icon: MinusCircle, dot: "bg-content2 text-muted", word: "Not asked", tone: "text-muted" },
  you: { icon: CheckCircle2, dot: "bg-ok text-white", word: "You · decided by raising it", tone: "text-ok" },
} as const;

export function OnBehalfRoute({ options, targetId }: { options: RaiseForOption[]; targetId: number }) {
  const line = lineToYou(options, targetId);
  if (line.length < 2) return null;
  // Read top-down like an org chart: the raiser at the top, the post at the bottom.
  const steps = stepsOf(line).reverse();
  return (
    <section
      aria-label="Approval route"
      className="pop-in overflow-hidden rounded-2xl border border-brand/20 bg-gradient-to-b from-brand-050/70 to-content1"
    >
      <div className="flex items-center gap-2 border-b border-brand/10 px-3.5 py-2.5">
        <span className="grid h-6 w-6 place-items-center rounded-full bg-brand/10 text-brand">
          <ArrowUp className="h-3.5 w-3.5" aria-hidden />
        </span>
        <span className="text-[11px] font-bold uppercase tracking-wider text-brand">Approval route</span>
      </div>

      <div className="px-3.5 pt-3">
        <div className="flex items-center gap-2 rounded-xl border border-dashed border-info/40 bg-info-bg/40 px-3 py-2 text-xs font-semibold text-info">
          <ArrowUp className="h-3.5 w-3.5 shrink-0" aria-hidden />
          Starts with the level above you
        </div>
      </div>

      <ol className="relative px-3.5 pb-1 pt-2">
        {steps.map(({ option, kind }, i) => {
          const look = LOOK[kind];
          const Icon = look.icon;
          const last = i === steps.length - 1;
          return (
            <li key={option.position_id} className="relative flex gap-3 pb-3">
              {!last && (
                <span aria-hidden className="absolute left-[11px] top-7 h-[calc(100%-1.25rem)] w-px bg-line" />
              )}
              <span className={`relative z-[1] mt-0.5 grid h-6 w-6 shrink-0 place-items-center rounded-full ${look.dot}`}>
                <Icon className="h-3.5 w-3.5" aria-hidden />
              </span>
              <div className={`min-w-0 flex-1 ${kind === "between" ? "opacity-70" : ""}`}>
                <div className={`text-[10px] font-bold uppercase tracking-wide ${look.tone}`}>{look.word}</div>
                <div className={`text-sm font-semibold leading-snug text-ink ${kind === "between" ? "line-through decoration-muted/60" : ""}`}>
                  {option.position_name}
                </div>
                <div className="truncate text-xs text-muted">
                  {kind === "you" ? "Your post"
                    : option.is_vacant ? "Vacant post" : option.holder_name ?? "—"}
                </div>
              </div>
            </li>
          );
        })}
      </ol>
      <p className="border-t border-brand/10 px-3.5 py-2.5 text-xs leading-relaxed text-body">
        {routeSentence(line)}
      </p>
    </section>
  );
}
