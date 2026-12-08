/**
 * One indent acknowledgement, as its approver reads it (2026-12-08).
 *
 * `/indents/acknowledgement-approvals/:id` — the Approvals inbox and the notification
 * both land here, and so does the receiver's "Open document". It answers, top to
 * bottom, the three questions an approver signs against:
 *
 *   1. What is this, and whose move is it?   the hero: number, state, one sentence.
 *   2. What does the receiver say arrived?    the lines, READ-ONLY by decision — an
 *      approver approves, returns or rejects a statement; they never rewrite it.
 *   3. What is the proof?                     the delivery photos, behind this
 *      document's own gate, and the ladder with every comment.
 *
 * Every press is optimistic (`useAckDocAction`): the ladder moves on the press and is
 * put back if the server refuses.
 */
import { useMemo, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  AlertTriangle, Camera, Check, CornerUpLeft, ExternalLink, FileImage, History,
  Lock, MapPin, PackageCheck, Send, ShieldCheck, Undo2, UserRound, UsersRound, XCircle,
} from "lucide-react";
import {
  Button, Card, ConfirmModal, EmptyState, ErrorBanner, PageHeader, SharedAttachmentViewer, useToast,
} from "@/shared/components";
import { useAuth } from "@/shared/auth/AuthContext";
import { indentApi } from "../api";
import type { AckDoc, ReceiptAttachment } from "../types";
import {
  AckLadder, AckStatusChip, ReasonModal, useAckDoc, useAckDocAction, type AckAction,
} from "../components/AckDocPanels";
import { ACK_STATUS, ackHeadline, ackNextStep, ackQuantities, ladderProgress } from "../components/ackDoc";

const num = (v?: number | null) =>
  Number(v ?? 0).toLocaleString(undefined, { maximumFractionDigits: 3 });

function Fact({ icon: Icon, label, children }: {
  icon: typeof UserRound; label: string; children: React.ReactNode;
}) {
  return (
    <div className="flex min-w-0 items-start gap-2.5">
      <span className="mt-0.5 grid h-8 w-8 shrink-0 place-items-center rounded-xl bg-content2 text-muted">
        <Icon className="h-4 w-4" aria-hidden />
      </span>
      <div className="min-w-0">
        <div className="text-[11px] font-semibold uppercase tracking-wider text-muted">{label}</div>
        <div className="truncate text-sm font-medium text-ink">{children}</div>
      </div>
    </div>
  );
}

function PhotoTile({ ackId, file, onOpen }: { ackId: number; file: ReceiptAttachment; onOpen: () => void }) {
  const isImage = (file.mime_type ?? "").startsWith("image/");
  const blob = useQuery({
    queryKey: ["ack-doc-photo", ackId, file.id],
    queryFn: () => indentApi.ackDocPhoto(ackId, file.id).then((b) => URL.createObjectURL(b)),
    enabled: isImage,
    staleTime: Infinity,
    gcTime: 10 * 60_000,
  });
  return (
    <button
      type="button"
      onClick={onOpen}
      className="group relative aspect-square overflow-hidden rounded-xl border border-line bg-content2 focus:outline-none focus-visible:ring-2 focus-visible:ring-brand/50"
      aria-label={`Open ${file.file_name}`}
    >
      {isImage && blob.data ? (
        <img src={blob.data} alt="" className="h-full w-full object-cover transition-transform duration-300 group-hover:scale-105" />
      ) : (
        <span className="grid h-full w-full place-items-center text-muted">
          {isImage ? <span className="h-full w-full animate-pulse bg-content3" /> : <FileImage className="h-6 w-6" aria-hidden />}
        </span>
      )}
      <span className="absolute inset-x-0 bottom-0 truncate bg-gradient-to-t from-black/60 to-transparent px-2 pb-1.5 pt-4 text-left text-[10px] font-medium text-white">
        {file.file_name}
      </span>
    </button>
  );
}

export default function AcknowledgementApprovalPage() {
  const { ackId: raw } = useParams();
  const ackId = Number(raw);
  const [params] = useSearchParams();
  const nav = useNavigate();
  const toast = useToast();
  const { me } = useAuth();
  const doc = useAckDoc(Number.isFinite(ackId) ? ackId : null);
  const photos = useQuery({
    queryKey: ["ack-doc-photos", ackId],
    queryFn: () => indentApi.ackDocPhotos(ackId),
    enabled: Number.isFinite(ackId) && Boolean(doc.data),
  });
  const [asking, setAsking] = useState<null | AckAction>(null);
  const [viewing, setViewing] = useState<number | null>(null);

  const act = useAckDocAction(Number.isFinite(ackId) ? ackId : null, (action, next) => {
    setAsking(null);
    const words: Record<AckAction, string> = {
      approve: next.status === ACK_STATUS.APPROVED
        ? `${next.ack_no} approved. ${next.submitted_by_name ?? "The receiver"} confirms it next.`
        : `${next.ack_no} approved and sent to ${next.current_approver_name ?? "the next level"}.`,
      reject: `${next.ack_no} rejected. Nothing entered stock.`,
      return: `${next.ack_no} returned to ${next.submitted_by_name ?? "the receiver"}.`,
      confirm: `${next.ack_no} confirmed. The goods are in stock.`,
      withdraw: `${next.ack_no} withdrawn.`,
      resubmit: `${next.ack_no} resubmitted.`,
    };
    toast.success(words[action]);
  });

  const back = { to: "/approvals", label: "Back to Approvals" };
  const ack: AckDoc | undefined = doc.data;
  const photoList = photos.data ?? [];
  const totals = useMemo(() => ({
    accepted: (ack?.items ?? []).reduce((s, i) => s + Number(i.received_qty || 0), 0),
    rejected: (ack?.items ?? []).reduce((s, i) => s + Number(i.rejected_qty || 0), 0),
  }), [ack?.items]);

  if (doc.isLoading) {
    return (
      <div className="space-y-4" aria-busy="true">
        <PageHeader title="Acknowledgement" back={back} />
        <div className="animate-pulse space-y-4">
          <div className="h-40 rounded-3xl bg-content1" />
          <div className="grid gap-4 lg:grid-cols-3">
            <div className="h-72 rounded-3xl bg-content1 lg:col-span-2" />
            <div className="h-72 rounded-3xl bg-content1" />
          </div>
        </div>
      </div>
    );
  }
  if (!ack) {
    return (
      <div className="space-y-4">
        <PageHeader title="Acknowledgement" back={back} />
        <ErrorBanner error={doc.error} />
        <Card className="p-4">
          <EmptyState title="This acknowledgement is not open to you"
            hint="It may belong to another project, or the link is out of date." />
        </Card>
      </div>
    );
  }

  const isSubmitter = me?.employee.id != null && me.employee.id === ack.submitted_by_id;
  const myTurn = ack.can_approve || ack.can_reject || ack.can_return;
  const progress = ladderProgress(ack.ladder);
  const decisionView = params.get("decision") === "1";
  const damaged = (ack.condition ?? "").toUpperCase() === "DAMAGED";

  return (
    <div className="space-y-4 pb-24">
      <PageHeader
        eyebrow="Indent acknowledgement"
        title={ack.ack_no}
        back={back}
        actions={isSubmitter ? (
          <Button variant="subtle" onClick={() => nav(`/indents/acknowledgements/${ack.indent_id}`)}>
            <PackageCheck className="h-4 w-4" /> My receipt
          </Button>
        ) : undefined}
      />

      <ErrorBanner error={act.error} />

      {/* 1. What is it, and whose move. */}
      <section className="relative overflow-hidden rounded-3xl bg-content1 p-5 shadow-[0_1px_3px_rgba(16,24,40,0.05)] sm:p-7">
        <div aria-hidden className="pointer-events-none absolute -right-16 -top-16 h-56 w-56 rounded-full bg-brand/5 blur-2xl" />
        <div className="relative flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0 max-w-2xl">
            <div className="flex flex-wrap items-center gap-2">
              <AckStatusChip status={ack.status} />
              {myTurn && (
                <span className="inline-flex items-center gap-1 rounded-full bg-brand px-2.5 py-0.5 text-[11px] font-bold uppercase tracking-wide text-white">
                  Your turn
                </span>
              )}
              {decisionView && !myTurn && (
                <span className="text-[11px] font-semibold uppercase tracking-wide text-muted">Your decision is recorded</span>
              )}
            </div>
            <h1 className="mt-2 font-display text-2xl font-bold leading-tight text-ink sm:text-3xl">
              {myTurn ? "Does this receipt look right?" : ackHeadline(ack.status, isSubmitter)}
            </h1>
            <p className="mt-1.5 text-sm leading-relaxed text-body">
              {myTurn
                ? `${ack.submitted_by_name ?? "The receiver"} says ${ackQuantities(ack)} arrived against ${ack.indent_no}. Approve it, return it for a fix, or reject it. Stock moves only after every level approves and the receiver confirms.`
                : ackNextStep(ack, isSubmitter)}
            </p>
          </div>
          <div className="grid grid-cols-2 gap-3 text-right">
            <div className="rounded-2xl bg-ok-bg/60 px-4 py-3">
              <div className="font-display text-2xl font-bold tabular-nums text-ok">{num(totals.accepted)}</div>
              <div className="text-[11px] font-semibold uppercase tracking-wider text-ok/80">accepted</div>
            </div>
            <div className={`rounded-2xl px-4 py-3 ${totals.rejected > 0 ? "bg-warn-bg/70" : "bg-content2"}`}>
              <div className={`font-display text-2xl font-bold tabular-nums ${totals.rejected > 0 ? "text-warn" : "text-muted"}`}>{num(totals.rejected)}</div>
              <div className={`text-[11px] font-semibold uppercase tracking-wider ${totals.rejected > 0 ? "text-warn/80" : "text-muted"}`}>returned</div>
            </div>
          </div>
        </div>

        <div className="relative mt-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <Fact icon={PackageCheck} label="Indent">
            <Link to={`/indents/${ack.indent_id}`} className="inline-flex items-center gap-1 text-brand hover:underline">
              {ack.indent_no} <ExternalLink className="h-3 w-3" aria-hidden />
            </Link>
          </Fact>
          <Fact icon={UserRound} label="Received by">
            {ack.submitted_by_name ?? "—"}
            {ack.submitted_position_name && <span className="text-muted"> · {ack.submitted_position_name}</span>}
          </Fact>
          <Fact icon={UsersRound} label={ack.raised_for_position_name ? "Raised for" : "Raised by"}>
            {ack.raised_for_position_name
              ? <>{ack.raised_for_position_name}<span className="text-muted"> · {ack.raised_for_employee_name ?? "vacant"}</span></>
              : ack.requested_by_name ?? "—"}
          </Fact>
          <Fact icon={MapPin} label="Delivered to">
            {ack.delivery_point_name ?? ack.project_name ?? "—"}
          </Fact>
        </div>

        {(damaged || ack.remarks) && (
          <div className={`relative mt-5 flex items-start gap-2 rounded-2xl border px-4 py-3 text-sm ${
            damaged ? "border-bad/30 bg-bad-bg/50 text-bad" : "border-line bg-content2 text-body"}`}>
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
            <span>
              {damaged && <b className="font-semibold">Reported damaged. </b>}
              {ack.remarks}
            </span>
          </div>
        )}
      </section>

      <div className="grid gap-4 lg:grid-cols-3">
        <div className="space-y-4 lg:col-span-2">
          {/* 2. What the receiver says arrived — read-only. */}
          <section className="rounded-3xl bg-content1 p-5 shadow-[0_1px_3px_rgba(16,24,40,0.05)] sm:p-6">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-sm font-semibold uppercase tracking-wider text-muted">What arrived</h2>
              <span className="inline-flex items-center gap-1.5 rounded-full bg-content2 px-2.5 py-1 text-[11px] font-semibold text-muted">
                <Lock className="h-3 w-3" aria-hidden /> As counted by the receiver · not editable
              </span>
            </div>
            <ul className="mt-3 divide-y divide-line">
              {ack.items.map((item) => {
                const approved = Number(item.approved_quantity ?? 0);
                const before = Number(item.already_received ?? 0);
                const now = Number(item.received_qty || 0);
                const back = Number(item.rejected_qty || 0);
                const after = before + now;
                const pct = approved > 0 ? Math.min(100, (after / approved) * 100) : 0;
                const prevPct = approved > 0 ? Math.min(100, (before / approved) * 100) : 0;
                return (
                  <li key={item.id} className="py-3.5">
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div className="min-w-0">
                        <div className="truncate text-sm font-semibold text-ink">{item.item_name ?? item.item_code}</div>
                        <div className="font-mono text-[11px] text-muted">{item.item_code}</div>
                      </div>
                      <div className="flex items-baseline gap-4 text-right tabular-nums">
                        <div>
                          <div className="text-lg font-bold text-ok">{num(now)}</div>
                          <div className="text-[10px] font-semibold uppercase tracking-wide text-muted">accepted {item.uom_code ?? ""}</div>
                        </div>
                        {back > 0 && (
                          <div>
                            <div className="text-lg font-bold text-warn">{num(back)}</div>
                            <div className="text-[10px] font-semibold uppercase tracking-wide text-muted">returned</div>
                          </div>
                        )}
                      </div>
                    </div>
                    {approved > 0 && (
                      <div className="mt-2">
                        <div className="relative h-1.5 overflow-hidden rounded-full bg-content2">
                          <div className="absolute inset-y-0 left-0 rounded-full bg-ok/30" style={{ width: `${pct}%` }} />
                          <div className="absolute inset-y-0 left-0 rounded-full bg-ok" style={{ width: `${prevPct}%` }} />
                        </div>
                        <div className="mt-1 text-[11px] text-muted">
                          {num(before)} received before · this adds {num(now)} · {num(approved)} approved on the indent
                        </div>
                      </div>
                    )}
                    {(item.rejections ?? []).length > 0 && (
                      <ul className="mt-2 flex flex-wrap gap-1.5">
                        {(item.rejections ?? []).map((r, i) => (
                          <li key={i} className="rounded-full bg-warn-bg px-2 py-0.5 text-[11px] font-medium text-warn">
                            {num(r.quantity)} {r.reason ? r.reason.replace(/_/g, " ").toLowerCase() : "returned"}
                            {r.comment ? ` — ${r.comment}` : ""}
                          </li>
                        ))}
                      </ul>
                    )}
                  </li>
                );
              })}
            </ul>
          </section>

          {/* 3. The proof. */}
          <section className="rounded-3xl bg-content1 p-5 shadow-[0_1px_3px_rgba(16,24,40,0.05)] sm:p-6">
            <h2 className="flex items-center gap-2 text-sm font-semibold uppercase tracking-wider text-muted">
              <Camera className="h-4 w-4" aria-hidden /> Delivery photos
              <span className="rounded-full bg-content2 px-2 py-px text-[11px] tabular-nums">{photoList.length || ack.photo_count}</span>
            </h2>
            {photos.isLoading ? (
              <div className="mt-3 grid grid-cols-3 gap-2 sm:grid-cols-5">
                {[0, 1, 2, 3, 4].map((k) => <div key={k} className="aspect-square animate-pulse rounded-xl bg-content2" />)}
              </div>
            ) : photoList.length === 0 ? (
              <p className="mt-3 text-sm text-muted">No photos were attached.</p>
            ) : (
              <div className="mt-3 grid grid-cols-3 gap-2 sm:grid-cols-5">
                {photoList.map((file, i) => (
                  <PhotoTile key={file.id} ackId={ack.id} file={file} onOpen={() => setViewing(i)} />
                ))}
              </div>
            )}
          </section>
        </div>

        <aside className="space-y-4">
          <section className="rounded-3xl bg-content1 p-5 shadow-[0_1px_3px_rgba(16,24,40,0.05)]">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold uppercase tracking-wider text-muted">Approval ladder</h2>
              <span className="text-xs tabular-nums text-muted">{progress.done}/{progress.total}</span>
            </div>
            <div className="mt-4">
              <AckLadder steps={ack.ladder} status={ack.status} submitterName={ack.submitted_by_name}
                         viewerIsSubmitter={isSubmitter} />
            </div>
          </section>
          {ack.history.length > 0 && (
            <section className="rounded-3xl bg-content1 p-5 shadow-[0_1px_3px_rgba(16,24,40,0.05)]">
              <h2 className="flex items-center gap-2 text-sm font-semibold uppercase tracking-wider text-muted">
                <History className="h-4 w-4" aria-hidden /> History
              </h2>
              <ol className="mt-3 space-y-2.5">
                {ack.history.map((h, i) => (
                  <li key={i} className="text-xs">
                    <div className="text-body">
                      <b className="font-semibold text-ink">{h.actor_name ?? "System"}</b>{" "}
                      {h.action.replace(/_/g, " ").toLowerCase()}
                      {h.stage_name ? <span className="text-muted"> · {h.stage_name}</span> : null}
                    </div>
                    {h.comments && <div className="mt-0.5 italic text-muted">“{h.comments}”</div>}
                    {h.acted_at && <div className="mt-0.5 text-[11px] text-muted">{new Date(h.acted_at).toLocaleString()}</div>}
                  </li>
                ))}
              </ol>
            </section>
          )}
        </aside>
      </div>

      {myTurn && (
        <div className="fixed inset-x-0 bottom-0 z-20 border-t border-line bg-content1/95 px-4 py-3 backdrop-blur sm:left-auto sm:right-6 sm:bottom-6 sm:rounded-2xl sm:border sm:shadow-2xl">
          <div className="flex flex-wrap items-center justify-end gap-2">
            <span className="mr-auto hidden text-xs text-muted sm:inline">
              {ack.current_stage_name ?? "Your level"} · {ackQuantities(ack)}
            </span>
            {ack.can_return && (
              <Button variant="subtle" onClick={() => setAsking("return")} disabled={act.isPending}>
                <CornerUpLeft className="h-4 w-4" /> Return
              </Button>
            )}
            {ack.can_reject && (
              <Button variant="dangerSoft" onClick={() => setAsking("reject")} disabled={act.isPending}>
                <XCircle className="h-4 w-4" /> Reject
              </Button>
            )}
            {ack.can_approve && (
              <Button onClick={() => setAsking("approve")} disabled={act.isPending}>
                <Check className="h-4 w-4" /> {act.isPending && act.variables?.action === "approve" ? "Approving…" : "Approve"}
              </Button>
            )}
          </div>
        </div>
      )}

      {!myTurn && (ack.can_confirm || ack.can_resubmit || ack.can_withdraw) && (
        <div className="fixed inset-x-0 bottom-0 z-20 border-t border-line bg-content1/95 px-4 py-3 backdrop-blur sm:left-auto sm:right-6 sm:bottom-6 sm:rounded-2xl sm:border sm:shadow-2xl">
          <div className="flex flex-wrap items-center justify-end gap-2">
            <span className="mr-auto hidden text-xs text-muted sm:inline">Your receipt · {ackQuantities(ack)}</span>
            {ack.can_withdraw && (
              <Button variant="subtle" onClick={() => setAsking("withdraw")} disabled={act.isPending}>
                <Undo2 className="h-4 w-4" /> Withdraw
              </Button>
            )}
            {ack.can_resubmit && (
              <Button onClick={() => act.mutate({ action: "resubmit" })} disabled={act.isPending}>
                <Send className="h-4 w-4" /> {act.isPending && act.variables?.action === "resubmit" ? "Resubmitting…" : "Resubmit as is"}
              </Button>
            )}
            {ack.can_confirm && (
              <Button onClick={() => setAsking("confirm")} disabled={act.isPending}>
                <ShieldCheck className="h-4 w-4" /> Confirm acknowledgement
              </Button>
            )}
          </div>
        </div>
      )}

      <ConfirmModal
        isOpen={asking === "confirm"}
        title={`Confirm ${ack.ack_no}?`}
        message={
          <span>
            Every level has approved. Confirming receives <b>{ackQuantities(ack)}</b> into stock
            and raises the returns for anything not accepted. This is the last step and cannot be undone.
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
      <ConfirmModal
        isOpen={asking === "approve"}
        title={`Approve ${ack.ack_no}?`}
        message={
          <span>
            You are approving <b>{ackQuantities(ack)}</b> as received.
            {progress.total - progress.done > 1
              ? " It then goes to the next level."
              : ` ${ack.submitted_by_name ?? "The receiver"} then confirms it, and only that moves stock.`}
          </span>
        }
        confirmLabel="Approve"
        tone="success"
        busy={act.isPending}
        error={act.error}
        onConfirm={() => act.mutate({ action: "approve" })}
        onClose={() => setAsking(null)}
      />
      <ReasonModal
        open={asking === "return"}
        title={`Return ${ack.ack_no} to ${ack.submitted_by_name ?? "the receiver"}?`}
        message="They can resubmit it as it is, or withdraw it and count again. Say what needs fixing."
        confirmLabel="Return"
        required
        busy={act.isPending}
        error={act.error}
        onConfirm={(reason) => act.mutate({ action: "return", comments: reason })}
        onClose={() => setAsking(null)}
      />
      <ReasonModal
        open={asking === "reject"}
        title={`Reject ${ack.ack_no}?`}
        message="Nothing enters stock and the approval ends. The goods stay open to be acknowledged again."
        confirmLabel="Reject"
        required
        danger
        busy={act.isPending}
        error={act.error}
        onConfirm={(reason) => act.mutate({ action: "reject", comments: reason })}
        onClose={() => setAsking(null)}
      />

      {viewing !== null && (
        <SharedAttachmentViewer
          attachments={photoList}
          initialIndex={viewing}
          onClose={() => setViewing(null)}
          onDownload={(file) => indentApi.ackDocPhoto(ack.id, file.id)}
        />
      )}
    </div>
  );
}
