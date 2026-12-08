/**
 * Acknowledgement documents (2026-12-08): the pieces both doors draw.
 *
 * - `AckLadder`: the frozen approval ladder, rung by rung — who, what they said, when.
 * - `AckDocStatusCard`: the receiver's card on the receipt page while an
 *   acknowledgement is open, carrying the receiver's own presses (confirm, resubmit,
 *   withdraw).
 * - `useAckDocAction`: every press on an acknowledgement, OPTIMISTIC — the card, the
 *   ladder and the acknowledgements list move the moment the button is pressed and are
 *   rolled back if the server refuses. The server's answer replaces the guess.
 */
import { useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import {
  ArrowUpRight, CheckCircle2, CircleDashed, CircleSlash, Clock3, CornerUpLeft,
  PackageCheck, RotateCcw, Send, ShieldCheck, Undo2, XCircle,
} from "lucide-react";
import { Link } from "react-router-dom";
import { Button, ConfirmModal, Textarea } from "@/shared/components";
import { useAuth } from "@/shared/auth/AuthContext";
import { indentApi, indentKeys, useIndentAccountScope, type IndentAccountScope } from "../api";
import type { AckDoc, AckDocSummary, AckLadderStep, Acknowledgement } from "../types";
import {
  ACK_STATUS, ackHeadline, ackNextStep, ackQuantities, ackStatusMeta, isOpenAck, ladderProgress,
  optimisticAck, type AckTone,
} from "./ackDoc";

export type AckAction = "approve" | "reject" | "return" | "confirm" | "withdraw" | "resubmit";

const TONE_CLASS: Record<AckTone, { ring: string; chip: string; bar: string; glow: string }> = {
  info: { ring: "border-info/30", chip: "bg-info-bg text-info", bar: "bg-info", glow: "from-info-bg/70" },
  warn: { ring: "border-warn/40", chip: "bg-warn-bg text-warn", bar: "bg-warn", glow: "from-warn-bg/70" },
  ok: { ring: "border-ok/40", chip: "bg-ok-bg text-ok", bar: "bg-ok", glow: "from-ok-bg/70" },
  bad: { ring: "border-bad/40", chip: "bg-bad-bg text-bad", bar: "bg-bad", glow: "from-bad-bg/70" },
  neutral: { ring: "border-line", chip: "bg-content2 text-muted", bar: "bg-muted", glow: "from-content2/70" },
};

export function AckStatusChip({ status }: { status: string }) {
  const meta = ackStatusMeta(status);
  return (
    <span className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[11px] font-bold uppercase tracking-wide ${TONE_CLASS[meta.tone].chip}`}>
      {meta.label}
    </span>
  );
}

function when(iso?: string | null): string | null {
  if (!iso) return null;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  return d.toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

const STEP_ICON: Record<string, { icon: typeof CheckCircle2; cls: string; word: string }> = {
  done: { icon: CheckCircle2, cls: "bg-ok text-white", word: "Approved" },
  current: { icon: Clock3, cls: "bg-info text-white ring-4 ring-info/20", word: "Waiting" },
  upcoming: { icon: CircleDashed, cls: "bg-content2 text-muted", word: "Next" },
  skipped: { icon: CircleSlash, cls: "bg-content2 text-muted", word: "Skipped" },
  rejected: { icon: XCircle, cls: "bg-bad text-white", word: "Rejected" },
  returned: { icon: CornerUpLeft, cls: "bg-warn text-white", word: "Returned" },
};

/** The ladder, top to bottom, ending in the receiver's own confirmation. */
export function AckLadder({ steps, status, submitterName, viewerIsSubmitter = false }: {
  steps: AckLadderStep[];
  status: string;
  submitterName?: string | null;
  /** Only the receiver is told "Your turn" on the last rung. */
  viewerIsSubmitter?: boolean;
}) {
  const finalState = status === ACK_STATUS.CONFIRMED ? "done"
    : status === ACK_STATUS.APPROVED ? "current" : "upcoming";
  const rows: (AckLadderStep & { final?: boolean })[] = [
    ...steps,
    {
      sequence: 9999, stage_name: "Receiver confirms", final: true,
      approver_names: submitterName ? [submitterName] : [], state: finalState,
    },
  ];
  const ended = status === ACK_STATUS.REJECTED || status === ACK_STATUS.WITHDRAWN;
  return (
    <ol className="relative space-y-0" aria-label="Approval ladder">
      {rows.map((step, i) => {
        const look = STEP_ICON[step.state] ?? STEP_ICON.upcoming;
        const Icon = step.final && step.state !== "done" ? PackageCheck : look.icon;
        const last = i === rows.length - 1;
        const dim = ended && step.final;
        return (
          <li key={`${step.sequence}-${i}`} className={`relative flex gap-3 pb-4 ${dim ? "opacity-40" : ""}`}>
            {!last && (
              <span aria-hidden className={`absolute left-[15px] top-8 h-[calc(100%-1.5rem)] w-0.5 rounded-full ${
                step.state === "done" ? "bg-ok/60" : "bg-line"}`} />
            )}
            <span className={`relative z-[1] grid h-8 w-8 shrink-0 place-items-center rounded-full transition-all duration-300 ${look.cls}`}>
              <Icon className="h-4 w-4" aria-hidden />
            </span>
            <div className="min-w-0 flex-1 pt-0.5">
              <div className="flex flex-wrap items-baseline gap-x-2">
                <span className="text-sm font-semibold text-ink">{step.stage_name ?? `Level ${step.sequence}`}</span>
                <span className={`text-[11px] font-semibold uppercase tracking-wide ${
                  step.state === "current" ? "text-info" : step.state === "done" ? "text-ok"
                    : step.state === "rejected" ? "text-bad" : step.state === "returned" ? "text-warn" : "text-muted"}`}>
                  {step.final && step.state === "current" ? (viewerIsSubmitter ? "Your turn" : "Waiting") : look.word}
                </span>
              </div>
              <div className="truncate text-xs text-muted">
                {step.actor_name
                  ? <>by <span className="font-medium text-body">{step.actor_name}</span>{when(step.acted_at) ? ` · ${when(step.acted_at)}` : ""}</>
                  : step.approver_names.length ? step.approver_names.join(", ") : step.final ? "The receiver" : "Resolved when it gets there"}
              </div>
              {step.comments && (
                <p className="mt-1 rounded-lg bg-content2 px-2.5 py-1.5 text-xs italic text-body">“{step.comments}”</p>
              )}
            </div>
          </li>
        );
      })}
    </ol>
  );
}

/* ------------------------------------------------------------------------- */

function patchListRow(qc: QueryClient, ackId: number, next: AckDocSummary | null) {
  qc.setQueriesData<Acknowledgement[]>({ queryKey: ["indent-acknowledgements"] }, (rows) =>
    rows?.map((row) => {
      if (row.open_acknowledgement?.id !== ackId) return row;
      const open = next && isOpenAck(next) ? next : null;
      return { ...row, open_acknowledgement: open, can_acknowledge: !open };
    }));
}

/**
 * Every press on an acknowledgement, optimistic. `onDone` runs after the server has
 * agreed, with its answer.
 */
export function useAckDocAction(ackId: number | null, onDone?: (action: AckAction, ack: AckDoc) => void) {
  const qc = useQueryClient();
  const scope = useIndentAccountScope();
  return useMutation({
    mutationFn: ({ action, comments }: { action: AckAction; comments?: string }) =>
      indentApi.ackDocAct(ackId!, action, comments),
    onMutate: async ({ action, comments }) => {
      if (ackId === null) return {};
      const key = indentKeys.ackDoc(scope, ackId);
      await qc.cancelQueries({ queryKey: key });
      await qc.cancelQueries({ queryKey: ["indent-acknowledgements"] });
      const previousDoc = qc.getQueryData<AckDoc>(key);
      const previousLists = qc.getQueriesData<Acknowledgement[]>({ queryKey: ["indent-acknowledgements"] });
      if (previousDoc) qc.setQueryData(key, optimisticAck(previousDoc, action, comments));
      const summary = previousDoc ?? previousLists.flatMap(([, rows]) => rows ?? [])
        .map((r) => r.open_acknowledgement).find((a) => a?.id === ackId);
      if (summary) patchListRow(qc, ackId, optimisticAck(summary, action, comments));
      return { previousDoc, previousLists, key };
    },
    onError: (_error, _vars, context) => {
      if (!context?.key) return;
      if (context.previousDoc) qc.setQueryData(context.key, context.previousDoc);
      context.previousLists?.forEach(([k, data]) => qc.setQueryData(k, data));
    },
    onSuccess: (ack, { action }) => {
      qc.setQueryData(indentKeys.ackDoc(scope, ack.id), ack);
      patchListRow(qc, ack.id, ack);
      onDone?.(action, ack);
    },
    onSettled: (ack) => {
      void qc.invalidateQueries({ queryKey: ["indent-acknowledgements"] });
      void qc.invalidateQueries({ queryKey: ["approvals"] });
      void qc.invalidateQueries({ queryKey: ["indent-fulfilment"] });
      if (ack) {
        void qc.invalidateQueries({ queryKey: indentKeys.detail(scope, ack.indent_id) });
        void qc.invalidateQueries({ queryKey: indentKeys.journey(scope, ack.indent_id) });
      }
    },
  });
}

export function useAckDoc(ackId: number | null, scope?: IndentAccountScope, seed?: AckDocSummary | null) {
  const own = useIndentAccountScope();
  return useQuery({
    queryKey: indentKeys.ackDoc(scope ?? own, ackId ?? 0),
    queryFn: () => indentApi.ackDoc(ackId!),
    enabled: ackId !== null,
    // The list row already carries the summary: draw the card from it at once.
    placeholderData: seed ? ({ ...seed, items: [], ladder: [], history: [], photo_count: 0,
      can_approve: false, can_reject: false, can_return: false } as AckDoc) : undefined,
    refetchInterval: (q) => (q.state.data && isOpenAck(q.state.data) ? 30_000 : false),
  });
}

/** A press that needs words: return, reject, withdraw. */
export function ReasonModal({ open, title, message, confirmLabel, required, danger, busy, error, onConfirm, onClose }: {
  open: boolean;
  title: string;
  message: ReactNode;
  confirmLabel: string;
  required: boolean;
  danger?: boolean;
  busy?: boolean;
  error?: unknown;
  onConfirm: (reason: string) => void;
  onClose: () => void;
}) {
  const [reason, setReason] = useState("");
  const close = () => { setReason(""); onClose(); };
  return (
    <ConfirmModal
      isOpen={open}
      title={title}
      message={message}
      confirmLabel={confirmLabel}
      danger={danger}
      tone={danger ? undefined : "warning"}
      busy={busy}
      error={error}
      confirmDisabled={required && reason.trim().length < 3}
      onConfirm={() => onConfirm(reason.trim())}
      onClose={close}
    >
      <Textarea
        aria-label="Reason"
        placeholder={required ? "Say why — the receiver reads this" : "Optional note"}
        value={reason}
        maxLength={500}
        onChange={(e) => setReason((e.target as HTMLInputElement).value)}
      />
      <div className="mt-1 text-right text-[11px] text-muted">{reason.length}/500</div>
    </ConfirmModal>
  );
}

/* ------------------------------------------------------------------------- */

/**
 * The receiver's card while an acknowledgement is open — or just ended, so the person
 * sees what happened to the press they made.
 */
export function AckDocStatusCard({ summary, onConfirmed }: {
  summary: AckDocSummary;
  onConfirmed?: (ack: AckDoc) => void;
}) {
  const doc = useAckDoc(summary.id, undefined, summary);
  const ack: AckDocSummary & Partial<AckDoc> = doc.data ?? summary;
  const { me } = useAuth();
  // The raiser and the post's holder can both open a receipt (raise-for); only the one
  // who submitted this acknowledgement is spoken to as "you".
  const mine = me?.employee.id == null || me.employee.id === ack.submitted_by_id;
  const meta = ackStatusMeta(ack.status);
  const tone = TONE_CLASS[meta.tone];
  const [asking, setAsking] = useState<null | "withdraw" | "confirm">(null);
  const act = useAckDocAction(summary.id, (action, next) => {
    setAsking(null);
    if (action === "confirm") onConfirmed?.(next);
  });
  const progress = ladderProgress(ack.ladder ?? []);
  const showProgress = (ack.ladder?.length ?? 0) > 0
    && ack.status !== ACK_STATUS.CONFIRMED && ack.status !== ACK_STATUS.WITHDRAWN;

  return (
    <section
      className={`relative overflow-hidden rounded-3xl border bg-content1 shadow-[0_1px_3px_rgba(16,24,40,0.05)] ${tone.ring}`}
      aria-live="polite"
    >
      <div aria-hidden className={`pointer-events-none absolute inset-x-0 top-0 h-24 bg-gradient-to-b ${tone.glow} to-transparent`} />
      <div className="relative grid gap-5 p-5 sm:p-6 lg:grid-cols-[1.25fr_1fr]">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-xs font-semibold text-muted">{ack.ack_no}</span>
            <AckStatusChip status={ack.status} />
          </div>
          <h2 className="mt-2 font-display text-xl font-bold leading-tight text-ink sm:text-2xl">
            {ackHeadline(ack.status, mine)}
          </h2>
          <p className="mt-1.5 max-w-prose text-sm leading-relaxed text-body">
            {ackNextStep(ack, mine)}
          </p>
          <p className="mt-2 text-xs text-muted">{ackQuantities(ack)}</p>

          {showProgress && (
            <div className="mt-4">
              <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wider text-muted">
                <span>Approvals</span>
                <span className="tabular-nums">{progress.done} of {progress.total}</span>
              </div>
              <div className="mt-1.5 h-2 overflow-hidden rounded-full bg-content2">
                <div className={`h-full rounded-full transition-all duration-500 ${tone.bar}`}
                     style={{ width: `${ack.status === ACK_STATUS.APPROVED ? 100 : progress.pct}%` }} />
              </div>
            </div>
          )}

          <div className="mt-5 flex flex-wrap items-center gap-2">
            {ack.can_confirm && (
              <Button onClick={() => setAsking("confirm")} disabled={act.isPending}>
                <ShieldCheck className="h-4 w-4" /> Confirm acknowledgement
              </Button>
            )}
            {ack.can_resubmit && (
              <Button onClick={() => act.mutate({ action: "resubmit" })} disabled={act.isPending}>
                <Send className="h-4 w-4" /> {act.isPending && act.variables?.action === "resubmit" ? "Resubmitting…" : "Resubmit as is"}
              </Button>
            )}
            {ack.can_withdraw && (
              <Button variant="subtle" onClick={() => setAsking("withdraw")} disabled={act.isPending}>
                <Undo2 className="h-4 w-4" />
                {ack.status === ACK_STATUS.RETURNED_FOR_CORRECTION ? "Withdraw and count again" : "Withdraw"}
              </Button>
            )}
            {(ack.status === ACK_STATUS.REJECTED || ack.status === ACK_STATUS.WITHDRAWN) && (
              <span className="inline-flex items-center gap-1.5 text-xs font-medium text-body">
                <RotateCcw className="h-3.5 w-3.5" aria-hidden /> The receipt below is open again.
              </span>
            )}
            <Link
              to={`/indents/acknowledgement-approvals/${ack.id}`}
              className="ml-auto inline-flex min-h-11 items-center gap-1 rounded-lg px-2 text-xs font-semibold text-brand hover:underline"
            >
              Open document <ArrowUpRight className="h-3.5 w-3.5" aria-hidden />
            </Link>
          </div>
          {act.error && (
            <p className="mt-2 text-xs font-medium text-bad">
              {(act.error as Error).message || "That did not go through. Nothing changed."}
            </p>
          )}
        </div>

        <div className="rounded-2xl border border-line bg-content1/80 p-4">
          {doc.isLoading && !(ack.ladder?.length) ? (
            <div className="space-y-3" aria-busy="true">
              {[0, 1, 2].map((k) => (
                <div key={k} className="flex animate-pulse gap-3">
                  <span className="h-8 w-8 rounded-full bg-content2" />
                  <span className="mt-1 h-3 w-40 rounded bg-content2" />
                </div>
              ))}
            </div>
          ) : (
            <AckLadder steps={ack.ladder ?? []} status={ack.status} submitterName={ack.submitted_by_name}
                       viewerIsSubmitter={mine} />
          )}
        </div>
      </div>

      <ConfirmModal
        isOpen={asking === "confirm"}
        title={`Confirm ${ack.ack_no}?`}
        message={
          <span>
            Every level has approved. Confirming receives{" "}
            <b>{ackQuantities(ack)}</b> into stock and raises the returns for anything not accepted.
            This is the last step and cannot be undone.
          </span>
        }
        confirmLabel="Confirm and receive"
        tone="success"
        busy={act.isPending}
        error={act.error}
        onConfirm={() => act.mutate({ action: "confirm" })}
        onClose={() => setAsking(null)}
      />
      <ReasonModal
        open={asking === "withdraw"}
        title={`Withdraw ${ack.ack_no}?`}
        message="Nothing has entered stock. Withdrawing ends the approval and opens the receipt again, so you can count and acknowledge afresh."
        confirmLabel="Withdraw"
        required={false}
        busy={act.isPending}
        error={act.error}
        onConfirm={(reason) => act.mutate({ action: "withdraw", comments: reason })}
        onClose={() => setAsking(null)}
      />
    </section>
  );
}
