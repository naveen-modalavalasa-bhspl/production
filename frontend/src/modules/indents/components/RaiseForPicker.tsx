/**
 * "Raise for" — the indent form's choice of WHOSE indent this is (2026-12-08).
 *
 * Shown only to a login holding `indent.create_for_reportee` (the server says so in
 * `can_raise_for_others`). A closed field reads like a person card: who, which post,
 * where the goods land. Open, it is a searchable list of the reporting tree, nearest
 * level first, each row stating the holder (or that the post is vacant), who it
 * reports to and the delivery point — the three things a manager checks before
 * raising on somebody else's behalf. Arrow keys move, Enter picks, Escape closes.
 */
import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { Check, ChevronDown, MapPin, Search, UserRound, UsersRound, X } from "lucide-react";
import type { RaiseForOption } from "../types";
import {
  depthLabel, filterRaiseFor, holderLine, initials, receiverSentence,
} from "./raiseFor";

interface Props {
  options: RaiseForOption[];
  /** The chosen post; null = the raiser's own. */
  value: number | null;
  onChange: (positionId: number | null) => void;
  loading?: boolean;
  disabled?: boolean;
  /** How many posts report to the raiser in all (the list may be capped). */
  total?: number;
}

function Avatar({ option, size = "md" }: { option: RaiseForOption; size?: "sm" | "md" }) {
  const dims = size === "sm" ? "h-8 w-8 text-[11px]" : "h-10 w-10 text-xs";
  if (option.is_vacant) {
    return (
      <span className={`${dims} grid shrink-0 place-items-center rounded-full border border-dashed border-warn/60 bg-warn-bg text-warn`}>
        <UserRound className="h-4 w-4" aria-hidden />
      </span>
    );
  }
  return (
    <span className={`${dims} grid shrink-0 place-items-center rounded-full font-bold ${
      option.is_self ? "bg-brand text-white" : "bg-brand-050 text-brand"}`}>
      {initials(option.holder_name ?? option.position_name)}
    </span>
  );
}

function Chip({ children, tone = "muted" }: { children: React.ReactNode; tone?: "muted" | "warn" | "brand" }) {
  const cls = tone === "warn" ? "bg-warn-bg text-warn"
    : tone === "brand" ? "bg-brand-050 text-brand" : "bg-content2 text-muted";
  return (
    <span className={`inline-flex shrink-0 items-center whitespace-nowrap rounded-full px-2 py-px text-[10px] font-bold uppercase tracking-wide ${cls}`}>
      {children}
    </span>
  );
}

export function RaiseForPicker({ options, value, onChange, loading, disabled, total }: Props) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const box = useRef<HTMLDivElement>(null);
  const search = useRef<HTMLInputElement>(null);
  const listId = useId();

  const self = options.find((o) => o.is_self) ?? null;
  const chosen = options.find((o) => o.position_id === value) ?? self;
  const rows = useMemo(() => filterRaiseFor(options, query), [options, query]);
  const reportees = options.filter((o) => !o.is_self).length;

  useEffect(() => {
    if (!open) return;
    setActive(Math.max(0, rows.findIndex((r) => r.position_id === chosen?.position_id)));
    const t = window.setTimeout(() => search.current?.focus(), 30);
    const close = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    return () => { window.clearTimeout(t); document.removeEventListener("mousedown", close); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  useEffect(() => { setActive(0); }, [query]);

  const pick = (o: RaiseForOption) => {
    onChange(o.is_self ? null : o.position_id);
    setOpen(false);
    setQuery("");
  };

  const onKey = (e: KeyboardEvent) => {
    if (e.key === "ArrowDown") { e.preventDefault(); setActive((i) => Math.min(rows.length - 1, i + 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setActive((i) => Math.max(0, i - 1)); }
    else if (e.key === "Enter" && rows[active]) { e.preventDefault(); pick(rows[active]); }
    else if (e.key === "Escape") { e.preventDefault(); setOpen(false); }
  };

  useEffect(() => {
    if (!open) return;
    document.getElementById(`${listId}-${active}`)?.scrollIntoView?.({ block: "nearest" });
  }, [active, open, listId]);

  const onBehalf = chosen && !chosen.is_self;

  return (
    <div ref={box} className="relative">
      <button
        type="button"
        disabled={disabled || loading}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label="Raise this indent for"
        onClick={() => setOpen((v) => !v)}
        className={`group flex min-h-[56px] w-full items-center gap-3 rounded-2xl border px-3 py-2 text-left transition-all
          focus:outline-none focus-visible:ring-2 focus-visible:ring-brand/40 disabled:opacity-60
          ${onBehalf ? "border-brand/40 bg-brand-050/50 shadow-sm" : "border-line bg-content1 hover:border-brand/30"}`}
      >
        {loading || !chosen ? (
          <span className="h-10 w-10 shrink-0 animate-pulse rounded-full bg-content2" />
        ) : <Avatar option={chosen} />}
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm font-semibold text-ink" title={chosen?.position_name ?? undefined}>
            {loading ? "Loading your team…" : chosen?.position_name ?? "Your position"}
          </span>
          <span className="mt-0.5 flex min-w-0 items-center gap-1.5">
            {onBehalf && <Chip tone="brand">On behalf</Chip>}
            {chosen?.is_vacant && <Chip tone="warn">Vacant</Chip>}
            <span className="truncate text-xs text-muted">
              {chosen ? (chosen.is_self ? "Your own indent" : chosen.is_vacant ? "" : holderLine(chosen)) : ""}
              {chosen?.delivery_point?.warehouse_name
                ? ` · delivers to ${chosen.delivery_point.warehouse_name}` : ""}
            </span>
          </span>
        </span>
        <ChevronDown className={`h-4 w-4 shrink-0 text-muted transition-transform ${open ? "rotate-180" : ""}`} aria-hidden />
      </button>

      {chosen && (
        <p className={`mt-1.5 flex items-start gap-1.5 text-xs ${chosen.is_vacant ? "text-warn" : "text-muted"}`}>
          <UsersRound className="mt-px h-3.5 w-3.5 shrink-0" aria-hidden />
          <span>{receiverSentence(chosen)}</span>
        </p>
      )}

      {open && (
        <div
          className="pop-in absolute left-0 right-0 z-50 mt-2 overflow-hidden rounded-2xl border border-line bg-content1 shadow-2xl"
          onKeyDown={onKey}
        >
          <div className="flex items-center gap-2 border-b border-line px-3 py-2">
            <Search className="h-4 w-4 shrink-0 text-muted" aria-hidden />
            <input
              ref={search}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search post, person, office or point"
              aria-label="Search positions"
              aria-controls={listId}
              aria-activedescendant={rows[active] ? `${listId}-${active}` : undefined}
              className="h-10 w-full bg-transparent text-sm text-ink outline-none placeholder:text-muted"
            />
            {query && (
              <button type="button" onClick={() => setQuery("")} aria-label="Clear search"
                className="grid h-8 w-8 place-items-center rounded-full text-muted hover:bg-content2">
                <X className="h-4 w-4" aria-hidden />
              </button>
            )}
          </div>
          <div className="flex items-center justify-between px-3 pb-1 pt-2 text-[11px] font-semibold uppercase tracking-wider text-muted">
            <span>{reportees} post{reportees === 1 ? "" : "s"} report to you</span>
            {total !== undefined && total > reportees && <span>showing {reportees} of {total}</span>}
          </div>
          <ul id={listId} role="listbox" className="max-h-[22rem] overflow-y-auto px-1.5 pb-1.5">
            {rows.length === 0 && (
              <li className="px-3 py-8 text-center text-sm text-muted">
                No post in your team matches “{query}”.
              </li>
            )}
            {rows.map((o, i) => {
              const selected = o.position_id === chosen?.position_id;
              return (
                <li
                  key={o.position_id}
                  id={`${listId}-${i}`}
                  role="option"
                  aria-selected={selected}
                  onMouseEnter={() => setActive(i)}
                  onClick={() => pick(o)}
                  className={`flex min-h-[52px] cursor-pointer items-center gap-3 rounded-xl px-2.5 py-2 transition-colors
                    ${i === active ? "bg-content2" : ""} ${selected ? "ring-1 ring-brand/40" : ""}`}
                >
                  <span className="flex shrink-0" style={{ paddingLeft: `${Math.min(o.depth, 4) * 10}px` }}>
                    <Avatar option={o} size="sm" />
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="flex items-start justify-between gap-1.5">
                      <span className="line-clamp-2 break-words text-sm font-semibold leading-snug text-ink">{o.position_name}</span>
                      {o.is_self ? <Chip tone="brand">You</Chip>
                        : o.is_vacant ? <Chip tone="warn">Vacant</Chip>
                          : <Chip>{depthLabel(o.depth)}</Chip>}
                    </span>
                    <span className="block truncate text-xs text-body">
                      {o.is_self ? "Your own indent" : holderLine(o)}
                      {o.role_name ? <span className="text-muted"> · {o.role_name}</span> : null}
                    </span>
                    {(o.delivery_point?.warehouse_name || o.reports_to_position_name) && (
                      <span className="mt-0.5 flex items-center gap-1 truncate text-[11px] text-muted">
                        {o.delivery_point?.warehouse_name && (
                          <>
                            <MapPin className="h-3 w-3 shrink-0" aria-hidden />
                            <span className="truncate">
                              {o.delivery_point.warehouse_name}
                              {o.delivery_point.tier_label ? ` (${o.delivery_point.tier_label})` : ""}
                            </span>
                          </>
                        )}
                        {!o.is_self && o.reports_to_position_name && (
                          <span className="truncate">· reports to {o.reports_to_position_name}</span>
                        )}
                      </span>
                    )}
                  </span>
                  {selected && <Check className="h-4 w-4 shrink-0 text-brand" aria-hidden />}
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </div>
  );
}
