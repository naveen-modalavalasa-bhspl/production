import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Modal, ModalBody, ModalContent, ModalFooter, ModalHeader } from "@heroui/react";
import { Download } from "lucide-react";
import { Button, ErrorBanner } from "@/shared/components";
import { errorMessage } from "@/shared/api/errors";
import { indentApi } from "../api";
import type { AckInvoice, AckInvoiceKind, AckInvoiceLine } from "../types";
import { comboText, invoiceFileName, money, qty } from "./ackInvoice";

/**
 * The invoice for what a site has acknowledged — in part or in full (2026-12-05).
 *
 * Opened from the Acknowledgements list, only on an indent with something signed for
 * and only for a login holding `indent.invoice`. Everything here is SERVED
 * (`GET /api/warehouse/acknowledgements/{id}/invoice`): the brand / batch split of
 * each line, its price and where that price came from, GST off the HSN code. The
 * Download button fetches the same invoice as a plain PDF.
 */
export function AckInvoiceModal({ indentId, onClose, kind = "indent" }: {
  /** The indent id — or, with `kind="issue"`, the direct issue's id. */
  indentId: number | null;
  onClose: () => void;
  kind?: AckInvoiceKind;
}) {
  const invoice = useQuery({
    queryKey: ["ack-invoice", kind, indentId],
    queryFn: () => indentApi.ackInvoice(indentId as number, kind),
    enabled: indentId != null,
  });
  const [downloading, setDownloading] = useState(false);
  const [downloadError, setDownloadError] = useState<string | null>(null);

  const download = async (inv: AckInvoice) => {
    setDownloading(true);
    setDownloadError(null);
    try {
      const blob = await indentApi.ackInvoicePdf(inv.indent_id, kind);
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = invoiceFileName(inv.invoice_no);
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
    } catch (error) {
      setDownloadError(errorMessage(error));
    } finally {
      setDownloading(false);
    }
  };

  const inv = invoice.data;
  return (
    <Modal isOpen={indentId != null} onOpenChange={(open) => { if (!open) onClose(); }}
           placement="center" scrollBehavior="inside" size="5xl">
      <ModalContent>
        {() => (
          <>
            <ModalHeader className="flex-col items-start gap-1">
              <span>Invoice{inv ? ` ${inv.invoice_no}` : ""}</span>
              {inv && (
                <span className="text-xs font-normal text-muted">
                  {inv.acknowledgement_status === "FULL" ? "Fully" : "Partly"} acknowledged
                  {" · "}{inv.document_kind === "ISSUE" ? "Issue" : "Indent"} {inv.indent_no} · {inv.invoice_date}
                </span>
              )}
            </ModalHeader>
            <ModalBody>
              <ErrorBanner error={invoice.error ?? downloadError} />
              {invoice.isLoading && <p className="text-sm text-muted">Loading invoice…</p>}
              {inv && <InvoiceBody inv={inv} />}
            </ModalBody>
            <ModalFooter>
              <Button variant="ghost" onClick={onClose}>Close</Button>
              {inv && (
                <Button onClick={() => void download(inv)} disabled={downloading}>
                  <Download className="h-4 w-4" /> {downloading ? "Preparing…" : "Download PDF"}
                </Button>
              )}
            </ModalFooter>
          </>
        )}
      </ModalContent>
    </Modal>
  );
}

function Party({ title, rows }: { title: string; rows: [string, string | null | undefined][] }) {
  return (
    <div className="rounded-lg border border-line p-3 text-sm">
      <div className="mb-1 font-semibold text-ink">{title}</div>
      {rows.filter(([, value]) => value).map(([label, value]) => (
        <div key={label + value} className="text-body">
          {label ? <span className="text-muted">{label}: </span> : null}{value}
        </div>
      ))}
    </div>
  );
}

function InvoiceBody({ inv }: { inv: AckInvoice }) {
  const { seller, bill_to: bill, ship_to: ship } = inv;
  return (
    <div className="space-y-4">
      <div className="grid gap-3 md:grid-cols-3">
        <Party title="Seller" rows={[
          ["", seller.name], ["", seller.address], ["GSTIN", seller.gstin],
          ["Phone", seller.phone], ["Email", seller.email],
          ["Dispatched from", seller.dispatched_from],
        ]} />
        <Party title="Bill to" rows={[
          ["", bill.name], ["GSTIN", bill.gstin], ["Project", bill.project],
          ["Department", bill.department], ["Office", bill.office],
          [inv.document_kind === "ISSUE" ? "Issued to" : "Requested by", bill.requested_by],
        ]} />
        <Party title="Ship to" rows={[
          ["", ship.name], ["", ship.address], ["Contact", ship.contact_person],
          ["Phone", ship.contact_phone],
          ["Consignment(s)", inv.consignment_nos.join(", ") || null],
        ]} />
      </div>

      {inv.unpriced_lines > 0 && (
        <div className="rounded-lg border border-warn/40 bg-warn-bg p-2 text-sm text-warn">
          {inv.unpriced_lines} row{inv.unpriced_lines === 1 ? " has" : "s have"} no price on
          its batch, GRN, issue or item master — add the item's purchase price to bill it.
        </div>
      )}

      <div className="overflow-x-auto">
        <table className="w-full min-w-[56rem] border-collapse text-sm">
          <thead>
            <tr className="border-b border-line text-left text-xs text-muted">
              {["#", "Item", "HSN", "Brand / Variant / Model", "Batch", "Qty", "Rate",
                "Price basis", "Taxable", "GST %", "GST", "Amount"].map((h) => (
                <th key={h} className="px-2 py-2 font-semibold">{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {inv.lines.map((line: AckInvoiceLine) => (
              <tr key={line.line_no} className="border-b border-line align-top">
                <td className="px-2 py-2">{line.line_no}</td>
                <td className="px-2 py-2">
                  <div className="font-mono text-xs">{line.item_code}</div>
                  <div>{line.item_name}</div>
                </td>
                <td className="px-2 py-2">{line.hsn_code ?? "—"}</td>
                <td className="px-2 py-2">{comboText(line) || "—"}</td>
                <td className="px-2 py-2">
                  {line.batch_no ?? "—"}
                  {line.expiry_date && <div className="text-xs text-muted">Exp {line.expiry_date}</div>}
                </td>
                <td className="px-2 py-2 tabular-nums">{qty(line.quantity)} {line.uom_code ?? ""}</td>
                <td className="px-2 py-2 tabular-nums">{money(line.rate)}</td>
                <td className="px-2 py-2 text-xs text-muted">{line.price_source_label}</td>
                <td className="px-2 py-2 tabular-nums">{money(line.taxable_amount)}</td>
                <td className="px-2 py-2 tabular-nums">{qty(line.gst_rate)}</td>
                <td className="px-2 py-2 tabular-nums">{money(line.gst_amount)}</td>
                <td className="px-2 py-2 tabular-nums font-semibold">{money(line.total_amount)}</td>
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr className="font-semibold">
              <td className="px-2 py-2" colSpan={5}>Total</td>
              <td className="px-2 py-2 tabular-nums">{qty(inv.total_quantity)}</td>
              <td colSpan={2} />
              <td className="px-2 py-2 tabular-nums">{money(inv.subtotal)}</td>
              <td />
              <td className="px-2 py-2 tabular-nums">{money(inv.gst_total)}</td>
              <td className="px-2 py-2 tabular-nums">{money(inv.grand_total)}</td>
            </tr>
          </tfoot>
        </table>
      </div>
    </div>
  );
}
