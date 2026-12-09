# SCM ERP — Project Rules & Architecture

Doc precedence: **04 overrides 03 overrides 02 overrides 01** where they conflict.
Full specs: `docs/01_BUILD_GUIDE.md`, `docs/02_ADDENDUM.md`, `docs/03_HCM_AND_DB.md`,
`docs/04_SCM_BUSINESS_FLOW.md` (the business owner's end-to-end flow — the authority on
what the system must do). Read them before making structural changes.

Stack: FastAPI (async) + SQLAlchemy 2.0 async + Alembic + **MySQL** (prod) +
React 18 + Vite + TypeScript + TanStack Query + axios + Tailwind v4.

---

## How to run

**Backend** (from `backend/`) — MySQL only, no SQLite fallback:
```
py -3.11 -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt
copy .env.example .env          # set DATABASE_URL=mysql+aiomysql://root:<pw>@127.0.0.1:3306/scm_erp
# create the schema once (MySQL must be running):  CREATE DATABASE scm_erp;
# A NEW database is built by bootstrap, not by Alembic: 46 tables (stock, the warehouse
# inbound/outbound documents, the masters chain, sys_doc_series, sys_local_credentials)
# were created by create_all or by hand and no migration creates them, and twelve later
# migrations then ALTER them — replaying that history from empty stops on the first one.
# bootstrap creates the tables from the models, stamps Alembic at head, seeds
# permissions/roles/menu, provisions each module and mints the `admin` login. No demo
# rows, no masters: log in, run the HCM sync, then load the masters. Idempotent.
.venv/Scripts/python -m scripts.bootstrap
# An EXISTING database: run the SAME bootstrap after every pull. It runs
# `alembic upgrade heads`, then adds every table/column/index the models have and the
# database lacks, tops admin up to every permission and page, keeps admin's password
# (--reset-admin-password to reset it), and exits 1 with a list if anything is short.
$env:ALLOW_DEMO_DATA="true"       # development only; demo seeds are blocked otherwise
.venv/Scripts/python -m scripts.seed
# --reload-dir app: without it the reloader also watches .venv, so a pip install
# triggers a several-hundred-file reload that can wedge the server.
.venv/Scripts/python -m uvicorn app.main:app --reload --reload-dir app   # :8000
# In a CONTAINER it is gunicorn, not uvicorn: one uvicorn process is one CPU core for
# the whole deployment (backend/gunicorn.conf.py). Locally the single process is fine
# and RUN_SCHEDULERS defaults true, so the HCM sync still runs.
# Reachable from other machines on the LAN (needs CORS_ALLOW_PRIVATE_NETWORK=true
# in .env, and a one-off inbound firewall rule for ports 8000 and 5173):
.venv/Scripts/python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload --reload-dir app
.venv/Scripts/python -m pytest                            # 29 tests, on MySQL scm_erp_test
```
Tests create/use a separate `scm_erp_test` database from the same `.env` credentials.

**Frontend** (from `frontend/`):
```
npm install
npm run dev      # http://localhost:5173  (proxies /api -> :8000)
npm run build
```
**Demo logins**: `requester`, `approver`, `procurement`, `store`, `planthead`,
`admin`. The seed prints a unique one-time password for each newly created account.

---

## Architecture (import direction: modules → platform → shared → core, never reverse)

```
backend/app/
  core/        config, database, security, dependencies, exceptions, pagination
  shared/      enums.py (ALL statuses), models/master.py (mst_), numbering.py,
               schemas, masters_router.py
  platform/    (lead-owned, same rule as core/shared)
    hcm/       client, mappers, sync, service, router  — mirror of HCM (hcm_*)
    rbac/      permissions.py, service, router          — roles/permissions (rbac_*)
    workflow/  engine.py, resolver.py, conditions.py    — approval engine (wf_*)
    auth/      login + /api/auth/me
    settings/  sys_ tables (settings, doc numbers, sync log, sessions, credentials)
  modules/     inventory (stk_/inv_), indents (ind_), procurement (pro_),
               logistics (lgs_),
               alerts   — no tables: the catalog of popup/confirm copy, served so
                          every screen announces the same event the same way
               reports  — no tables: read-only ledgers (`ledgers.py` LedgerSpec) over
                          indents, wf_actions, stk_ledger and the warehouse documents,
                          with Excel/CSV export. Registered last: it reads every
                          module and nothing reads it back
               — each: models.py schemas.py service.py router.py tests/
               inventory is the BASE module: it imports nothing from app.modules, so
               indents can call allocate_for_indent() on approval without inverting
               the chain. It owns stock, reservations and material requests.
frontend/src/  shared/{api,auth,components,layout}, pages/, and
  modules/{indents,procurement,logistics}  — each mirrors the backend module:
               api.ts  types.ts  pages/  components/  tests/
```
Frontend modules mirror backend modules 1:1. Each frontend module owns a `tests/`
folder (Vitest) so a failure points at the module. Run: `npm test` (all) — tests
live beside the code they cover, never in a central folder.

### Frontend module pattern (so the team works in parallel)

- **UI comes from `@/shared/components`** (HeroUI-based kit): `Button, Card, StatCard,
  StatusPill, ResponsiveList, Can, PageHeader, Input, Select, Field`. Import these —
  never restyle primitives inside a module. HeroUI + the theme live in `hero.ts` /
  `src/index.css`; only the lead edits those and `src/shared/`.
- **A module dev only touches `src/modules/<name>/`.** Add a screen: create it in
  `pages/`, add a `<Route>` in `App.tsx`, and add a child row under the module's group
  in `scripts/seed.py` `PAGE_TREE`, then reseed. No shared files change.
- **Navigation is data-driven.** The left rail shows top-level modules only; a module's
  sub-pages surface as tabs, both derived from `rbac_pages` (`/api/auth/me` `menu[]`).
  To add/rename/reorder a screen in the menu, edit `PAGE_TREE` — not the layout.
- Colors/status come from the design tokens in `index.css` + `hero.ts`; use
  `StatusPill` for any document status and `StatCard` for KPIs.

Table prefixes = owning module: `hcm_ mst_ ind_ pro_ lgs_ stk_ rbac_ wf_ sys_`.
A module only creates tables with its own prefix.

## The business flow (each doc points BACKWARD to the previous)
Indent → PO (`indent_id`) → GRN (`po_id`) → Stock → Issue (`grn_id`/`indent_id`).
Handoffs: `create_po_from_indent`, `create_grn_from_po`, `qc_pass → move_stock`.

### Organisations: chosen once, carried forward, in the number, never NA (2026-11-05)

**The directory** (`platform/org_directory`, `ORG_SYNC_URL` + `ORG_SYNC_API_KEY`) is a feed
that is not HCM. `mst_organizations` and `mst_org_departments` are read-only copies keyed
on the feed's id, with **no link between them**: the feed states none, and equal ids
across the lists mean nothing. Settings > Organisation Masters has a tab for each. A bad
answer changes nothing (`parse_feed`); a row leaving the feed goes inactive. It runs after
every HCM sync and from Sync now. `hcm_departments` and Settings > Company are untouched
and still serve everything outside procurement.

**The rule** (`platform/doc_numbering/scope.py`): on Requisition, Consolidation, RFQ, Quotation,
Quote Change Request, PO and Despatch Note, organisation and department/project are copied
from the document before, or selected on this one, or the save is refused.
`{COMPANY}` is the organisation's first 3 letters and `{PROJECT}` the project, else the
department, through `org_scope.number_args`, the only place a number's scope is decided.
A draft takes a new number when its selection moves; submitted, all of it is fixed; on a
linked document the organisation is fixed from the start; one sheet cannot mix
organisations. There is deliberately no `{DEPT}` token: a document with only a project
would print NA in it.

- **A requisition raised by MR approval** has nobody at a form, so it holds `DRAFT-<mr>-<hex>`
  (`holding_number`) until the buyer selects the organisation, which is when it takes its
  number, and it cannot be submitted before that.
- **Older documents are left alone (decided).** No organisation and a real number means
  its fields, number and rules are exactly as before, on the server (`uses_org`) and on
  screen (`isOlderDocument`, `legacy`). Their old numbers keep their NA.
- **A supplier cannot select.** A quotation or despatch note raised from an older RFQ or
  PO is numbered as it always was and may read NA. Buyer-raised documents off older ones
  do ask (the award leaves the PO to `PriceComparePage`'s dialog via `OrganisationRequired`).
- **Outside procurement** (`next_number` with no `company`) nothing changed: GRNs, issues
  and transfers still use Settings > Company and can read NA without a project.
- Tests: `org_directory/tests/`, `procurement/tests/test_org_scope.py`,
  `frontend/.../procurement/tests/orgScope.test.ts`. Migration `d8f2b4a6c1e3`.

### The document number card: fields follow the series (2026-11-05)

Top of a document form: `DocumentNumberCard` (`shared/components`, rules in
`shared/documentNumber.ts`) over `platform/doc_numbering` (`GET /api/document-numbering/
{doc_type}/card` and `/preview`). Fields, options and every part of the number are SERVED
off `sys_doc_series`, so a pattern edit needs no screen edit. Organisation, project and
department are asked even when a pattern does not print them (`in_number: false`), because
the next document copies them. `DocumentScopeStrip` is the read-only version for documents
nobody fills a card for. Rolled out module by module: **Procurement is done**; indents,
inventory, warehouse, logistics and returns are next and still number as below.

- **The year is worked out from the date.** `next_number` never reads the year on the series
  row, which nothing updates, and which kept printing an old year after 31 March. A form may
  pick this year or last (`selectable_fiscal_years`); a linked document never inherits the
  year (`orgValueCarried`, `number_args(carried=True)`).
- **What fails silently if narrowed:** a pattern with {FY} has one counter per year
  (`scope_key_for`, `...|FY:2026-27`), and a yearly reset is skipped on it. Without both,
  picking last year repeats a number. `d9e3b5c7a1f4` moved existing counters under their year.
- **Defaults** (`openingValues`) never overwrite what a source supplied: organisation from
  `ORG_DEFAULT_NAME` (`.env`), else the first with a "please check" tag; project from HCM,
  then the browser's last choice, then the first with the tag; year today's.
- A form passes `ready` in the same update that copies its source, or the defaults run first.

### Fulfilment: one desk, and a signed allocation is terminal (2026-08-21)

**The Fulfilment Queue and Allocation Approvals are ONE screen** — the **Fulfilment
Desk**, `/inventory/fulfilment`, page code `inv_fulfilment_desk`. They were two halves
of a single decision: the queue listed what an indent was still owed and took the
decision, and a second screen signed it. Where a project's ladder says `NO_APPROVAL`
that second screen was a page with one button on it; where a real ladder is configured
the approver had to leave the numbers behind to go find the document. It is two tabs
now — **To allocate** and **To approve** — over the same rows, gated separately on
`allocation.create` and `allocation.approve`, so a storekeeper who allocates but does
not approve still sees one tab. `FulfilmentDeskPage` renders the two original page
components with `embedded`; neither keeps a second copy of the other's rules.

This is **not** a way around the ladder. Every press still goes through
`allocations.create` / `allocations.act`, which ask `platform/workflow/ladder` who
signs. How many presses a fulfilment takes is decided on Settings > Approvals Config,
per project, per document type — never in the screen.

`inv_fulfillment` and `inv_allocation_approvals` are in `page_registry.RETIRED_PAGES`
(`is_active = 0`, every grant kept), and `page.inv_fulfilment_desk.view` inherits from
`page.inv_fulfillment.view` — the wider of the two, since the buttons are still gated
one by one. Both old paths redirect; `/inventory/allocation-approvals` redirects
through `LegacyAllocationApprovalsRedirect` because the notification for an allocation
carried `?review=<id>` and a plain `<Navigate>` would have dropped it. The review and
monthly-cycle screens (`/inventory/allocation-approvals/:id`, `/cycle/:cycle`) never
moved.

**An approved allocation is TERMINAL.** It is never reopened, topped up or
re-approved. An indent served in rounds collects one allocation per round, each with
its own ladder, reservations and issue draft. `AWAITING_PROCUREMENT` is retired
(`a1c2e3f4b5d6` renames the rows; the enum value survives so an unmigrated database
still reads its old rows as signed).

The invariant that replaces it: **what an indent is still owed is READ, never stored.**
It is `approved − allocated − on order`, computed by
`indents.list_indents(has_remainder=True)` and by `fulfilment_batches` for a monthly
cycle. Arriving stock changes that answer by existing, so the indent returns to the
desk on its own and nothing has to be notified. The whole reopen machinery —
`reopen_for_available_stock`, `reopen_for_receipt`, `_prefill_from_shelf`,
`ON_APPROVED_HOOK` — is gone, and with it six defects that were one per doorway stock
can reach a shelf through. **Do not reintroduce a "wake the document" path.** If an
allocation needs to come back, the answer is a new allocation off the desk.

What is load-bearing because of it, all failing SILENTLY if narrowed:
`list_indents(has_remainder=True)`, `indents._SETTLED_MR_STATUSES` (its "on order"
term — `DRAFT` counts as settled: nobody is buying an unsubmitted request),
`SETTLED_ALLOCATION_STATUSES`, and `mark_mrs_received` (closing the MR is what stops
the quantity counting as on order). The module docstring on
`inventory/allocations.py` carries the full list.

Four defects fixed alongside, on the first-approval path where they always lived:
`apply_to_stock` now reads `reserve()`'s return and corrects the line down when the
point held less than was promised (it reserved short and still reported the full
number, so an indent closed ALLOCATED over stock nobody held); the "is it genuinely
spare" check is **warehouse-tier only**, since LIP/MDP stock counted as spare and
suppressed the material request; the one-press path takes `_assert_still_available`
under row locks before settling, because with `NO_APPROVAL` there is no later locked
check; and `create_mr_from_shortfall` deduplicates per indent **line**, not per indent
— per indent was enough while a shortage was raised once, and rounds of serving mean a
later shortage on the same indent is a different shortage that was being dropped.

### Raise for a reporting post; an acknowledgement is a document with a ladder (2026-12-08)

**Raise for** (`indents/raise_for.py`, permission `indent.create_for_reportee`, ticked per
Job Profile). A login holding it may raise an indent for ANY position under theirs in the
reporting tree (`parent_position_id`, breadth first), vacant ones included.
`IndentCreate.raised_for_position_id`; `GET /api/indents/options/raise-for` serves the
list (self first, then by depth, with holder, reports-to and delivery point). Never on an
STR. The indent then belongs to the TARGET: `position_id`, delivery point, ladder, project,
numbering, item eligibility and the monthly window all read a stand-in `subject` for the
target post (`raise_for.subject_for`). Stamped: `raised_for_position_*`,
`raised_for_employee_*`, `raised_by_position_*` (migration `e2a4c6e8b0d1`). The raiser keeps
sight of it through `raised_by_position_id` (`raised_for_condition`, ORed into both
visibility functions). **Who may receive** (`raise_for.can_receive`, used by acknowledge and
the receipt-photo routes): the raiser, or the post's holder; while it is vacant, the raiser
alone. The issued-to on the warehouse side defaults to the holder.

**Who signs, when it is raised for someone (2026-12-09).** Approval starts ABOVE THE
RAISER, never at the target: a DM raising for an LIP under an OE goes straight to the RM.
`ladder._on_behalf_floor` (context `raised_by_position_id`, only when the raiser is a
verified ancestor of the target) marks every level up to and including the raiser as
decided; the engine writes one SKIPPED `wf_actions` row per level ("Not asked" /
"Decided by raising it"), shown as "Level not asked" in the journey history. **A level
in the line nobody can sign (empty, inactive, raiser only) moves to the next level —
never filled from a peer on another line**; `_add_offline_rungs` only fills ranks absent
from the line altogether. The raiser is NEVER the holder of the post they raise for
(`holder_of(exclude_employee_id=)` — HCM lists a DM on an LIP post as an additional
charge; that post reads vacant, the raiser receives). Office, delivery point, vehicle
(parsed off the END of the post's office name, `raise_for.vehicle_from_office`, matched
in `trn_vehicles`) and SAC all come from the POST'S office, never the raiser's. Screens:
the form shows the target's vehicle/SAC read-only and `OnBehalfRoute` (the line from the
post up to you, and where approval starts); the journey, detail, approval and print
pages name the raiser's own post (`raised_by_position_name`), never the target's.

**The acknowledgement document** (`indents/acknowledgement_docs.py`, `ind_acknowledgements`
+ `_items`, `DocType.INDENT_ACKNOWLEDGEMENT`, series `indent_acknowledgement` / `ACK`).
`acknowledge_receipt` now SUBMITS one: `check_receipt` validates with no writes, the
counts are frozen on the document, then `ladder.find_ladder(project, INDENT_ACKNOWLEDGEMENT)`:
- **No ladder → applied at once** (`apply_receipt`, status CONFIRMED). Exactly the old
  behaviour; every project today.
- **A ladder → PENDING_APPROVAL** through `engine.start` (rungs below the raiser skip).
  Approvers (`indent.acknowledge.approve`, inherits `indent.approve`) approve, return
  (always to the submitter) or reject on `/indents/acknowledgement-approvals/:id`.
  **Quantities are NOT editable by anyone (decided)**; return or withdraw is the way to
  recount. When the last rung signs it is APPROVED and **nothing has moved yet**: the
  SUBMITTER presses Confirm (`/confirm`), and only that press writes received quantities,
  stock, returns and the warehouse auto-acknowledgement (`apply_receipt`).
- One open acknowledgement per indent (`OPEN_ACK_STATUSES`), checked under the indent row
  lock. While one is open the receipt rows serve `open_acknowledgement` and
  `can_acknowledge = false`, and the screen draws no Acknowledge button at all
  (`AckDocStatusCard` instead). Receipt photos are FROZEN while PENDING/APPROVED
  (`assert_proof_editable`) — they are what the approvers signed against.
- Withdraw (submitter, any open state) and reject end it with nothing applied; the receipt
  opens again. Resubmit (after a return) re-checks the same counts.
Screens: `RaiseForPicker` (indent form), `AckDocStatusCard` (receipt page),
`AcknowledgementApprovalPage`, all presses optimistic through `useAckDocAction` (rolled
back on refusal). Rules are pure in `components/raiseFor.ts` and `components/ackDoc.ts`.
Tests: `indents/tests/test_raise_for_and_ack_docs.py`, `raiseFor.test.tsx`,
`ackDoc.test.ts`, `ackDocOptimistic.test.tsx`. Two mock-based receipt suites stub the
document layer through `tests/_ack_stubs.no_ladder`.

### Every GRN line has a price; acknowledged goods can be invoiced (2026-12-05)

- **GRN price** (`warehouse.service._apply_receipt_lines`, `_po_line_rates`): a line the
  PO names is priced BY the PO on the server, whatever the client sent — the despatch
  note, gate-entry and hand-added doors all used to arrive without it.
  `_assert_po_fulfilment` ties a hand-added line to its PO line first, so it is priced
  too. A purchase/direct line no order prices must carry a rate > 0, refused on save
  and again on submit (`receipt_line_price_gaps`). Not asked: a gate entry (`at_gate`)
  and transfer / consignment / return inwards (`_UNPRICED_RECEIPT_TYPES`). Screen:
  `ReceiptForm` shows the PO price locked ("From PO") and flags a missing one before Save.
- **Invoice** (`warehouse/ack_invoice.py`, `GET /api/warehouse/acknowledgements/{indent}/
  invoice` and `/invoice.pdf`, permission `indent.invoice` — fail-closed, ticked per role).
  Nothing is stored: it bills `ind_indent_items.received_qty` only, refused until > 0,
  spread over the posted issue lines that served each indent line (acknowledged issues
  first) so it splits by brand and batch, priced batch rate → GRN line rate → issue
  rate → ledger cost → item purchase price (the basis is shown on screen, not in the PDF), GST off the
  HSN code. The PDF uses the house style of `procurement/vendor_documents.py`. Screens:
  Invoice button on the Acknowledgements list and detail page (`AckInvoiceModal`).
  Tests: `warehouse/tests/test_grn_price_and_ack_invoice.py`, `indents/tests/ackInvoice.test.ts`.
- **Direct issues** (no indent, 2026-12-07): `ack_invoice.build_issue_invoice`,
  `GET /api/warehouse/acknowledgements/direct-issues/{issue}/invoice` (+ `.pdf`), same
  permission. Offered once the issue is ACKNOWLEDGED; bills what the receiver ACCEPTED per
  line — read off the acknowledgement's audit row (`received`), since an issue line has no
  received column — else what was sent. Button on the Direct issues tab and the issue's
  receipt page (`AckInvoiceModal kind="issue"`).

### An STR names its SOURCE; each approver's scope decides the act (2026-11-04)

- **Source is required on an STR** (`ind_indents.source_warehouse_id` + name/code
  snapshot, migration `c7e1a5f3d9b4`): refused on create, on edit and on submit
  without one (`indents._resolve_str_source`). The list is SERVED,
  `GET /api/indents/options/str-sources` → `locations.same_rank_points`: the points of
  posts at the SAME HCM RANK (`hcm_positions.role_id`) on the SAME TIER as the
  raiser's own point, network-wide, less his own — no role name in code. The tier is
  needed beside the rank: one rank (Store Keeper) staffs LIPs, MDPs and the main
  warehouse. "Which point is mine" reads ANY link (`own_linked_points`): an OE / DM /
  RM is linked to the branch MDP under a non-stocking section, so the shelf rule
  (`held_location_ids`) would say they hold nothing. The server does NOT re-check the
  rank on save (decided).
- **Approval** (`approvals/fulfilment.py`, `StrSourcePanel`, wording in `strDecision.ts`):
  `GET .../str-source` says whether the source is in the approver's scope
  (`location_ids_for_user`), the frozen ladder (`levels`, `next_level`, `_is_last_level`),
  what is already allocated and which of his points could serve it. In scope → **Approve
  & allocate from source** (`POST .../str-allocate`, through `issue_from_my_stock`,
  capped by what the point has free; the rest travels on). Outside → **Approve and forward
  to next level** (reason required). Either way, where the source cannot serve it → **Change
  source to my point** (reason required, recorded in `ind_str_source_changes`, shown on the
  route card), then allocate or only forward (`POST .../str-forward`). The STR's "Serve
  from own stock" button is hidden — one door.
- **Served in full ends the approval; only a remainder climbs (decided 2026-11-05).**
  `approve_indent` ends the ladder when nothing is owed. What fails SILENTLY if narrowed:
  a signed allocation RESERVES but drafts no issue while the STR is in approval
  (`indents._fulfilment_drafts`), `_settle_indent_approval` leaves the ending to that press,
  and the end hands over every signed allocation TOGETHER (`_finish_str_approval` →
  `_draft_str_issues` — the warehouse drafts `allocated − issued` per point, so one at a
  time the second of two from one point drafts nothing). A rejection or a return
  withdraws them and frees the stock (`allocations.withdraw_for_indent`). An STR's
  allocation states `requested_qty` = what it gives, or the remainder would raise a material
  request before the levels above were asked.
- **The approval screen edits what is LEFT and signs the WHOLE line** (`signedTotal`).
  Sending the field alone turned "10, with 6 served" into an approved 4, read as nothing
  owed, and the 4 still owed vanished. This was true of every indent type. A line may not
  be signed below what is allocated (`assert_str_approvable`).
- **Last level, source outside scope, something still owed → refused**
  (`assert_str_approvable`, decided 2026-11-05; replaces "approved to the source's desk").
  "Last" is the configured ladder running out, never HCM. The approver changes the source,
  returns or rejects, and the screen says an admin adds the level on Settings > Approvals
  Config. A source IN scope still goes to the Fulfilment Desk, where
  `list_indents(to_serve=True)` shows an approved STR only to logins that can draw from
  its source (`drawable_warehouse_ids`; None = unrestricted still sees all). The
  allocation proposal carries `str_source_warehouse_id` and every line opens on it.
- **Vehicle / SAC** follow the delivery point's TIER, served as `needs_vehicle_and_sac`
  (bottom rung only) on the indent detail and on `/api/stocking-points/mine` — the form
  no longer compares the point type to "LIP".
- Tests: `indents/tests/test_str_source.py`, `approvals/tests/strSourcePanel.test.tsx`.

### Stock transfers: siblings, a frozen destination, one receiving desk (2026-10-29)

- **A direct STO goes between SIBLINGS.** `whs_warehouses` has no parent column; a
  point's parent is READ off the reporting tree (`locations.parent_points`: the nearest
  higher-tier point held by an ancestor of any holder). `create_sto` refuses two points
  whose parents are both known and differ; an unknown parent is a gap in HCM, never a
  refusal. `GET /api/stock/sto/destinations` serves exactly that set to the form.
- **An STO's issue goes where the order was approved to.** `draft_issue_for_sto`
  carries `to_warehouse_id` onto the issue, `_record_sto_for_str_issue` does the same
  for an STR's order, and `update_issue` overwrites the client's destination with the
  order's — the screen's lock (`LockedDestination`) is only the visible half. Issues
  are served `sto_id/sto_no/sto_kind/sto_to_warehouse_*` (`_decorate_indent_types`).
  The issue form's four tiles (STR / STO / Indent / Direct, `IssueTypeTiles`) are
  presentation over the two backend `IssueType`s. Picking an STO on a NEW issue opens
  the issue it already has (`/options/stos`) — never a second draft.
- **Transfer context is read, never copied.** `issue_transfer_context` /
  `consignment_transfer_context` serve STR/STO no, destination, department, project,
  issued-to (code, phone), SAC, vehicle to the consignment form, the Dispatch confirm
  screen (`TransferContextStrip`) and the in-person handover prefill (empty boxes only).
- **Every transfer is received on Inventory > Stock Transfer > Acknowledgements**
  (`TransferAcknowledgements`, `ackPaths.ts`), at `/inventory/transfers/acknowledgements/*`
  — the same `AcknowledgementDetailPage`, mounted twice; an STR opened at the old
  `/indents/...` address redirects. Direct STOs come from
  `/acknowledgements/stock-transfers` (`_direct_issue_for(sto=True)`, which also admits
  the holder of the order's destination for a hand-over) and are signed through the
  direct-issue receipt, whose `credit_arrival` books the destination shelf. An STR is
  signable by its raiser OR whoever holds the shelf its STO is bound for
  (`indents._receives_str`, used by acknowledge, attach, remove and — on a miss only —
  `_assert_can_view_indent`). Do NOT put that point lookup into `_indent_visibility`:
  every indent read would pay two queries for it.

### A stock audit only takes stock off, and names what it takes (2026-10-31)

- **Never an addition.** `inventory.service.AUDIT_REASONS` (CYCLE_COUNT, DAMAGE, EXPIRY,
  SHORTAGE, QUALITY_REJECTION, OTHER) — EXCESS / OPENING_BALANCE stay in the enum for old
  rows only. A count above the system figure, a direct IN line and an inward reason are
  all refused on create; the inward auto-approve path is gone (every write-off waits for
  an approver or its STOCK_ADJUSTMENT chain); an old pending audit with an IN line can be
  rejected, never approved. Found stock comes in on a goods receipt.
- **Per brand / variant / model.** `AdjustmentItemIn.brand_id/variant_id/model_id` (None =
  every combination, the old shape): the system figure, the duplicate key and the
  write-off (`_write_off_combo` → `move_stock_out`) are that combination's only. A line
  saved before this (0/0/0, not `combination_any`) draws unbranded stock, else any.
- **Codes, per LOT** (`warehouse/audit_writeoff.py`): UNITS (serial/IMEI lot with units →
  exactly N picked by hand), CODES (asset/consumable lot, or a box-only lot of an item
  issued in containers → whole packs at any level + unit codes, total exactly N),
  QUANTITY (no codes). Validated when RAISED (`inventory.hooks.ON_ADJUSTMENT_VALIDATE`)
  and again under lock when POSTED (`ON_ADJUSTMENT_OUT` → `write_off`): a picked pack is
  consumed with every unit inside scrapped; a picked unit shrinks its pack; ancestors
  shrink; a pack and something inside it, a held pick, or one code on two lines are
  refused. Units and packs carry NO brand, so brands at one batch + location share one
  pool; `reconcile_key` is skipped on such a mixed lot (it reads one balance row).
- **Screen**: `/inventory/adjustments/new` (`StockAuditFormPage`, a full form — the modal
  `StockAuditForm` is gone), fed by `/api/warehouse/stock-audit/{items,lots,sources}`;
  `WriteOffPicker` + pure `auditPick.ts` (whole packs first in "Suggest"; serials never
  auto-picked). Tests: `warehouse/tests/test_audit_writeoff.py`, `inventory/tests/
  auditPick.test.ts`.

### An asked-for quantity may come DOWN, never go up (2026-11-03)

`app/shared/ceiling.py` (`assert_not_raised`, `ceiling_of`). Raising is new demand — a
new document with its own approval, never a number changed under a signature.
- **Material request**: `inv_material_request_items.requested_quantity` is set when the
  MR is raised (both doors submit at once). `revise_mr_items` (approver) and
  `correct_mr` (raiser after send-back) may lower or remove, never raise, and a
  correction may not add an item the MR never asked for or swap a line's item.
- **Requisition**: `pro_requisition_items.requested_quantity` — set at creation when
  drawn from MRs (`lock=True`), at SUBMIT for a hand-made one (free while DRAFT).
  `update_requisition` rewrites lines, so ceilings are carried by item + combination
  (`_req_line_key`); `submit_requisition` reads lines off the table, not `req.items`
  (stale after an edit).
- **Quotation amendment**: buyer's `propose_quote_change` and supplier's counter in
  `accept_quote_change` are capped at the RFQ line quantity (`_rfq_asked`).
- **Every change is recorded**: `inv_mr_qty_changes` / `pro_requisition_qty_changes`
  (from, to, ceiling, stage, who, post, why), served at `/quantity-changes` and drawn
  by the shared `QuantityChanges` card. Screens state the cap before Save (`LinePicker`
  `original_quantity` + `overCap`, MR detail/correction, quote change modal, supplier
  counter). Migrations `a7c9e1b3d5f8`, `b9d1f3a5c7e0`. Tests: `shared/tests/
  test_ceiling.py`, `inventory/tests/test_mr_quantity_ceiling.py`, `procurement/tests/
  test_quantity_ceiling.py`.

### An order is received ONCE, and what it still owes is READ (2026-09-08)

BHS/104/2026-27/PO0013 was received in full by REC0031 and then, the next day, in full
again by REC0033 — nineteen lines, every one at the whole ordered quantity, for goods
that were ordered once. Two independent causes, one per door, and neither was a
business rule that had been decided wrongly: there was no rule at all.

**`po_lines` was defined TWICE in `service.py`.** The second definition is the one
Python keeps, and it read `pro_po_items.received_quantity` — a column written by
exactly one path (`logistics.receive_grn`, the original build's rival GRN table) and by
nothing in this module, so it still reads `0.000` on every order received through
Material Inward. The first definition, which summed the receipts and dropped settled
lines, had been unreachable since the day the second was added. Two `async def` of one
name is an error nothing reports: the shadowed one simply stops running, and the only
symptom is a screen answering from the wrong code.
`test_only_one_po_lines_survives_the_module` now walks the module's AST for repeated
top-level names, because the class of bug is worth catching, not just the instance.

**And nothing at the save asked the order whether it still owed any of it.**
`_apply_receipt_lines` wrote `ordered_qty` straight through from the client.
`_assert_po_fulfilment` now refuses a receipt that takes more off a line than the order
still owes — per LINE, because a part delivery is normal and a settled line must not
stop the rest of the order arriving, and accumulated across the lines of THIS receipt
too, since the same PO line entered twice on one GRN is the same over-receipt in one
document. The message names what is left and which receipts took the rest; "already
received" on its own sends a storekeeper hunting through a list of GRNs.

`po_received_by_line` is the one definition of "what has this order already had", read
by the guard, by the PO prefill and by the despatch-note prefill. **Two answers that
could disagree is how the first one came to be wrong.**

- **Drafts count.** A receipt being written is a claim on the order — two storekeepers
  working one delivery must not each be offered the whole of it — and the way to
  release that claim is to CANCEL the receipt, which is the one status left out.
- **A document is capped by what was claimed BEFORE it existed** (`only_before`).
  Without that, the duplicate draft written today blocks an edit to the submitted
  receipt that legitimately took the goods last week, and the wrong one of the two is
  the one that cannot be saved.
- **A receipt is never counted against itself** (`exclude_receipt_id`, threaded through
  `?receipt_id=` on both prefill routes), or a saved receipt re-filling from its own
  order would be told the order owes nothing, by itself.
- **A line the order does not name is not capped by anything.** A delivery can carry a
  replacement or a sample, and refusing it would stop real goods at the gate over a
  paperwork mismatch.

**The despatch note is the second door and needed the same cap.** That prefill REPLACES
the form's lines with a complete statement of one delivery, so re-opening the same note
against a received order filled a whole second receipt with it. `_despatch_prefill_line`
caps the vendor's own figure at the outstanding quantity and drops a line with nothing
outstanding — a ceiling, never a floor: a vendor who sent 4 of the 15 still owed has
sent 4, and prefilling 15 would have the gate confirm goods that are not there.

**A settled order leaves the Material Inward dropdown, on two independent tests.**

`_sync_po_receipt_status` is the writer, and it derives BOTH figures from the receipts
— `pro_po_items.received_quantity` per line (set, never incremented: it is a cache of
the same sum `po_received_by_line` reads, so it cannot drift) and the order's own
status. It used to count only receipts where `is_stock_posted`, which is the wrong test
for an ORDER: a delivery booked in and waiting on QC or put-away is not a delivery
still to come, so the order sat at ACCEPTED_BY_SUPPLIER and went on offering itself for
a second receipt for as long as the first was in QC. It now counts every receipt from
SUBMITTED onward (`RECEIVED_RECEIPT_STATUSES`) and runs on **submit** as well as on
posting — and on **cancel**, because the way back matters as much as the way forward:
an order stuck at RECEIVED has left the dropdown, and the delivery that actually turns
up then has nowhere to be booked in. `_po_status_after` is that rule, pure and tested:
an order nothing has arrived against keeps the status it has (PARTIALLY_RECEIVED on a
zero total tells a buyer a delivery has started when none has), and a receipt never
reopens an order a person cancelled or closed.

`po_options` then filters on the status AND, separately, on whether anything is still
outstanding — derived off the same rows `_assert_po_fulfilment` reads, drafts included.
The derived half is not redundant: an order received before this landed still reads
ACCEPTED_BY_SUPPLIER and no migration is going to walk history, and a DRAFT receipt
claims goods without moving the order at all, which is right — a draft is a claim, not
a delivery. Together they hold the property that matters: **the dropdown offers exactly
the orders the save would accept.**

`scripts/sync_po_receipts.py` brings history forward (`--apply`; idempotent, and a bare
run only says what would change).

**A settled order a storekeeper reaches anyway says so on the form** — a saved
receipt's own order stays visible through the picker's fallback — in a banner naming
the receipts that took it, rather than through a toast that scrolls away.

### A material issue is one ask per item, split over the bins that serve it (2026-09-03)

An issue LINE names one batch and one bin. The shelf frequently does not: fifteen
monitors sitting five in one bay and ten in another are two picks. The form could
express only one of them, so a storekeeper wrote 15 against a bin holding 5, the unit
picker — correctly scoped to that line's own batch and bin — then offered 5 codes for a
line claiming 15, and the gap between "codes selected" and "issued quantity" was the
only hint anything was wrong. It was read as a defect in the picker. It was the
document being unable to say what was happening.

**A split is a sibling LINE, not a new table.** `out_issue_items` already carries
`indent_item_id`, already allows several rows per item, and every downstream reader is
already per line — the reservation stamp, `_issue_unit_supply`, `move_stock_out`, the
occupancy preview, `stk_ledger`. So two bins are two lines against one indent line and
nothing behind the screen changed.

**The invariant, which fails silently if narrowed:** `requested_qty` is DISTRIBUTED
across a group's splits, never repeated. `_apply_issue_lines` refuses a line requesting
nothing and refuses a line issuing more than it requests, and `out_issues.total_qty` is
a plain SUM over lines — so a group asking for 15 must have splits whose requested
quantities add to 15. Put the full ask on each split instead and the document silently
asks for double, and nothing downstream will say so.

**The SCREEN half is `issueSplits.ts` + `IssueSplitEditor`**: the flat line array read
as one row per item — the ask on the left, every pick that serves it stacked on the
right, under ONE set of column headings for the whole document. `normalizeSplits` puts
the group's ask back onto its picks once, on the way OUT to the server, so the number in
the Issue qty box stays the storekeeper's until Save. **There is deliberately no
automatic split**: which bay a quantity comes out of is the decision of the person
standing at the shelf, and the screen's job is to say what is there. The client
normalising the ask does not make `_apply_issue_lines` optional — it is still the only
thing standing between a mistyped split and a document that asks for double.

`GET /api/warehouse/issues/stock-sources` is where the splits come from — every
(batch, bin) an item can be drawn from, ordered expiry-then-batch-then-bin, so a screen
taking them in order is doing FIFO without knowing what FIFO is. Read off `stk_balance`
alone, NEVER off `whs_serial_numbers`: that table is one row per physical unit and holds
773k of them. It honours `_stock_offerable(indent_id)` for the same reason `bin_options`
does.

**The same shelf is stated at three widths, and each figure carries the word for which
one it is** (2026-09-08): the warehouse (`item_total_qty` / `item_available_qty`), the
batch (`batch_total_qty` / `batch_available_qty`) and the location (the row's own
`total_qty` / `drawable_qty`). The two outer ones are SERVED, denormalised onto every
row of the item, and must never be summed out of the list on screen: a location another
document has reserved outright is not offered as a source at all, so adding the rows up
reports a stocked shelf as empty. They are read off `stk_balance` unfiltered by
`_stock_offerable`, in one extra grouped query. A bare number beside a dropdown is the
thing that gets read as the wrong quantity, so the grid says "40 in this batch" and "10
at this location", never "40" and "10" — and the drawable column is "Can give **here**",
because it is the one figure that is only about the bay the pick names.

**Which identifier is being asked for is SERVED, never inferred in a screen.**
`enums.TRACKING_META` (`GET /api/warehouse/tracking-types`) names each kind, and
`IssueItemRead.tracking_type` says which one a line wants. A serial, an IMEI, an asset
tag and a consumable lot code are fifteen characters of upper case and digits apiece —
indistinguishable by eye — so a storekeeper holding a handset could not tell which of
its two printed numbers the line wanted. `_tracking_type` is deliberately WIDER than
`_unit_mode`: the latter answers "which column does the matcher validate against" and
folds an asset tag and a lot code into one CODE, because to a matcher they are the same
column. On the shelf they are two different labels in two different places. Do not
collapse the two — `test_an_asset_tag_and_a_lot_code_are_not_the_same_label` exists to
catch it.

The picker is scoped to one pick's own batch and bin (it always was) and now SAYS so,
because a correctly short list reads as missing stock otherwise. Parity is checked per
PICK: ten units over two bins with all ten codes on the first used to look complete.

### Copy a material issue; the issue type is a dropdown (2026-12-07)

**Copy** (list row icon and the issue page header, `issue.create`) opens
`material-issues/new?copy=<id>`: the header card (organisation, project / department,
year) is copied from the source and stays editable; Issue details (type, warehouse,
department, destination, issued-to) start EMPTY; lines carry item, brand / variant / model
and quantity only — no batch, location, codes, packs or indent line — and two picks of one
item come back as one line (`warehouse/issueCopy.ts`, tested). The card's defaults wait for
the copy (`ready`), so they never overwrite it. Choosing the From warehouse on a direct
issue now KEEPS its lines and drops only their picks (it used to clear them). The issue
type is `IssueTypeSelect`, a plain dropdown over the same four modes (was tiles).

### Material issues: floor pieces, holds, and one indent never issued twice (2026-10-07)

**A floor split numbers its children off the parent** — `…/WHI0013-001`, `-002` — via
`_next_child_issue_no`, counted over every child ever cut (cancelled ones included) so a
re-split never reprints a number. The screen draws the family (`SplitFamilyCard`) on the
parent AND on every child (`child_issues` serves siblings on a child).

**Double issue is refused at four doors, and each fails SILENTLY if narrowed:**
- `_guard_issue_indent_caps` — per TIER, approved quantity (chain legs are the same units).
- `_guard_point_reservation` — an indent line with a hold anywhere may take at most what
  is reserved AT THIS POINT minus other UNPOSTED issues' claims (`_unposted_claims`). This
  is what stops a second draft for the same three units; `indent_options` and
  `indent_issue_source` net the same claims, so the dropdown offers exactly what the save
  accepts. Skipped at a forwarding point (`_forwarding_point`).
- `_guard_network_own_stock` — across EVERY point, `issued − arrived on a DISPATCH
  receipt for the indent` (own stock, not pass-through) may not pass approved. The
  per-tier cap alone let the main warehouse re-serve an indent the LIP had already served.
- `post_issue` re-runs the cap and the network check against every OTHER live issue.

A split parent whose children are all cancelled returns to APPROVED **only if the indent
still has room for it**; otherwise it CLOSES having served nothing (`_sync_split_parent`) —
a fresh issue raised while it was split must not be doubled by the parent coming back.

**A direct issue (no indent) holds its own stock** under `RefType.ISSUE_HOLD`
(`_hold_direct_issue_stock`): taken on every save (released first), released on cancel and
reject, consumed by `post_issue`, handed piece by piece to floor children on a split.
`allocation.reserve_at` is the exact-spot reserve it uses (rule 7). `issue_stock_sources`
serves it as `issue_hold_qty`, apart from `own_reserved_qty`, so a manual issue's own hold
is never read as an allocation (which would switch the FEFO lock on). Open direct issues
saved before this: `scripts.hold_open_direct_issues` (`--apply`).

**The one FEFO swap past the same-day rule** (`_coded_swap_verdict`, mirrored by
`issueSplits.codedSwapBatches`): an item that must leave with a code per unit, allocated
out of a batch with NO free coded units, may move to the OLDEST batch here that has them —
never a later one. The hold relocates with it on save. `stock-sources` serves
`codes_required` / `has_unit_codes` (bounded EXISTS probes, never a COUNT).

`_realign_issue_reservations` reads a line naming a batch but no bay as "that batch,
wherever it stands" — it used to try relocating the hold onto bay 0, which does not exist.

Scenario tests: `warehouse/tests/test_issue_split_and_holds.py` (DB-backed).

### Codes, QC and packing follow the issue LINE, not the batch (2026-10-07)

**Asset/consumable codes are auto-assigned on every save** (`_auto_fill_codes`, from
`_reserve_issue_serials`): a CODE-mode line (`_unit_mode` — never SERIAL or IMEI) is
topped up FIFO from its OWN batch and bay via `_claim_units`, and the codes are held on
the units under the line's stamp, so they survive submit and approval. Codes the
storekeeper named stand. Serial and IMEI lines are untouched and still "picked after
approval". Project-held units are not auto-claimed (`_CLAIMED_REMARK_PREFIXES`).

**One batch from two bays is two lines all the way down.** After posting, units are
stamped per DOCUMENT; `_attribute_units_to_lines` hands them back by exact (batch, bay),
then batch, then item — plain line order gave the first line every unit of the batch.
`issue_dispatch_source`, the outward QC seed and `_apply_outbound_inspection_lines` all
read `_issue_units_by_line`; never group a posted issue's units by (item, batch).
`out_dispatch_items.issue_item_id` (+ `bin_code`, `c2e4a6b8d0f1`) carries the line onto
the consignment; `_apply_consignment_packages` holds a named line to its own accepted
quantity and its own codes, and `ConsignmentForm.lineKey` keys rows on it.

**Outward QC follows the item's `requires_qi`.** Only those lines go on the sheet
(`_line_needs_outward_qc`); an issue with none is NOT_REQUIRED and consignable at once.
`CONSIGNABLE_QC` and `INSPECTABLE_QC` are disjoint — an issue is offered to exactly one
desk. A sheet that failed everything still leaves unchecked lines packable
(`_outbound_qc_verdict` → PARTIAL). Tests: `test_issue_line_units.py` (pure),
`test_issue_auto_codes.py` (DB).

### A pick may move; FEFO decides how far (2026-09-08)

An issue drafted from an approved allocation names the batch and the bay inventory
reserved. The storekeeper standing at the shelf routinely finds neither: the pallet is
behind another, the bay was consolidated overnight. **Both may be changed, and the
hold follows** — but the two are not the same freedom.

**The storage location is his call.** One batch sitting in two bays is one batch;
FEFO cannot tell them apart, and which bay he walks to is not a decision the system
should be making. `LocationPicker` offers every location holding **that batch of that
item**, and the server checks only that the stock is there.

**The batch is FEFO's call.** The allocated batch was chosen earliest-expiry-first, so
a swap is allowed **only onto a batch expiring on the same day** — the single swap FEFO
cannot see. Reaching past an earlier batch onto a later one leaves the earlier stock to
expire and says nothing, which is why "no later than" is not the rule and neither is
"any batch with stock". A batch with **no recorded expiry matches only another with
none**: that is nobody having written a date down, not "never expires", and reading it
as a distant date makes an undated batch swappable for anything on the shelf.
`service._fefo_swap_allowed` is that rule, pure and tested without a database;
`_assert_issue_sources` applies it, and `issueSplits.allowedExpiries` states it in the
screen off the same rows. **A manual issue is not held to it** — nothing was signed to
depart from — so its batches are merely offered oldest-first, with the older one named
in a hint.

**`_assert_issue_sources` is also the first thing that ever checked the stock exists.**
A line may take what is free at its (batch, location) plus what THIS indent already
holds there — the same `drawable_qty` the screen shows — summed **per (item, batch,
location) across the picks**, because two picks on one bay each passing on their own is
how a bay gets over-drawn. Before it, a manual issue could promise a hundred units of
an item the point holds none of, and the mistake surfaced at `post_issue`, against a
document that had been through the whole ladder. Two reads for the document, never one
per line.

**Changing either frees the hold that was left.** `_realign_issue_reservations` runs on
create and on update: the reservation at the abandoned (bin, batch) is **released back
to `available_qty`, free to anybody**, and the same quantity is taken where the picks
now point (`allocation.relocate`, which owns the arithmetic — rule 7). The total held
never changes, so an issue drawing less than was allocated keeps the rest exactly where
it is; that is not a way to hand stock back. The grid says so before the press, per
item and once at the top.

**The pickers are built from `stock-sources`, not from `/options/batches` and
`/options/bins`.** Those return an id and a code, so the two decisions that actually
matter at the shelf — which batch expires first, how much is in the bay — were
invisible at the moment they were being taken. `BatchPicker` and `LocationPicker`
(`components/SourcePicker.tsx`) render expiry, days left, quantity and the walk down to
the location on every option, and the same detail on hover of the closed field. They
fetch nothing: the whole document's sources are already loaded once, where two Lookups
per pick over fifty picks were a hundred cached queries.

**`POST /api/warehouse/issues/unit-supply`** answers the OTHER question about a pick,
off the other table: how many physical units at that (batch, location) carry a serial,
IMEI or code the line could name. `stock-sources` is a quantity on `stk_balance`; this
is identity, on `whs_serial_numbers`. A pick can be sound on one and impossible on the
other. It exists because `units_available` on a saved line describes the bay the line
named **when it was last saved** — the moment a pick is repointed that number belongs
somewhere the storekeeper is no longer standing. **Bounded exactly as `_issue_unit_supply`
is**: the count stops at `need + 1`, so a figure equal to that means "at least", and it
never becomes the unbounded COUNT over 773k rows that CLAUDE.md warns about everywhere
else. One call for the whole grid, debounced 400 ms, deduplicated per combination
keeping the largest `need`.

**Lowering an issue quantity takes the surplus identifiers with it** (`trimUnits`, from
the tail — the last codes scanned are the ones still in the picker's hand).
`_reserve_issue_serials` refuses a pick naming more units than it issues, so before
this a storekeeper correcting 10 to 6 was sent back into the picker to unpick four by
hand.

**An issue can be raised with no indent at all.** `_build_issue` always allowed it —
only a LIP, the bottom of the chain where everything held arrived against a request, is
refused — but `IssueSplitEditor` was never given `onAddItem`, so the item picker
existed with no way to create the empty line it picks into. A main store issues to
departments, writes off scrap and moves stock for reasons no indent covers.

**And the item picker on an issue lists what the POINT holds, not the catalogue.**
`item_options` takes `warehouse_id` (decorates every row with `on_hand`, `batch_count`,
`location_count`) and `in_stock` (narrows to what can actually be issued). Both are
opt-in, so the GRN, put-away and inspection callers get exactly the list they had —
goods arrive for items a shelf has never seen, which is why the plain catalogue is
right there and wrong here. `on_hand` is DRAWABLE, by the same rule
`issue_stock_sources` uses, so the item list and the batch list underneath it can never
disagree about whether there is anything to take. **The whole catalogue stays one press
away** (`ItemPicker`'s "Show every item"): naming an item the system does not think is
there is a real thing a storekeeper has to do, and a picker that simply refuses is one
he works around. An item with nothing here is drawn "None here", and the row it lands
on says so in a sentence — the live database has 87 items in the master and 22 on the
main warehouse's floor, and picking one of the other 65 used to dead-end three
decisions deep: batch reading "nothing on the shelf" over location reading "pick the
batch first", with nothing anywhere saying **this point has never held that item**.
That band needs `sourcesReady`, because an empty source list means two different things
— still loading, and nothing here — and drawing the second before the first has settled
accuses a stocked warehouse of being empty.

### A delivery is acknowledged in STOPS, and each stop keeps its own proof (2026-09-19)

`/indents/acknowledgements/:id` is a journey, not a page of nested lists: the handover,
then one stop per package. One stop is on screen at a time and the rail above says
where you are — but nothing is locked, because a delivery is not a wizard and somebody
re-checking package two is not doing anything wrong. The receipt action itself is
unchanged and still SINGLE: one Acknowledge press in the footer, over everything
counted at every stop, enabled only once EVERY package is finished (counted, each item
photographed in that package, codes matched). There is no sign-off stop and no
Back/Next (2026-09-26); the bill moved onto the first consignment stop. A load gated
out with no transport request is named by its DSP number off the packing list, never
by the indent's.

**A photo belongs to the thing it is a photo OF.** The proof of a sealed load and the
proof of what was inside a particular carton are different evidence, and they used to
land in one pile — both packages read "1 photo" when one of them had been photographed,
and a dispute about carton two was answered with a picture of carton one. The package
rides on `doc_category` behind a separator (`RECEIPT_PHOTO::P-DISPATCH-4-PACKAGE-9`),
because `sys_attachments` is one flat table for every module with no column for it and
adding one is a platform change for a fact only this screen has (rule 4).

Both sides read the BASE and neither compares the whole string:
`service.ack_category_base` / `ack_category_scope` on the server,
`attachmentBase` / `attachmentScope` on the screen. That is what keeps every receipt
photo filed before this — all of them unscoped — a photo. Two consequences that fail
silently if narrowed: `add_receipt_attachment` validates the base and refuses a
malformed scope rather than trimming it (a shortened scope files proof against a
package nobody can find again), and `acknowledge_receipt`'s "is there any proof" check
reads the base too — matching the bare category counted only the handover, so a
requester who photographed every package and not the outside of the load was refused
for having no proof. Unscoped rows show at the FIRST handover stop, so nothing an
earlier receipt attached disappears from view.

What an approved item NOT in the opened package says is the list screen's own
vocabulary (`lineStage` / `STAGE` / `STAGE_HINT` in `acknowledgementParts`), so "On
order 8" carries its quantity here exactly as it does there. "With procurement" on its
own answers where the goods are and not how much of the line is there, and an indent
served in rounds — two of ten off the shelf, eight being bought in — is the common
case, not the exception.

### A receipt is proved ITEM by item, once each (2026-09-21)

A photo of the sealed pallet proves a delivery happened and nothing about what was in
it — and every dispute three weeks later is about one line: the wrong model of
handset, one crushed box of four. One package holding three items collected a single
photograph, so an argument about the second of them was answered with a picture of
the first.

So each line being acknowledged now needs a picture of ITSELF, and the rule is per
LINE and never per unit: sixty cables are photographed once. A rule that scaled with
the quantity would be satisfied by sixty pictures of one bundle — sixty times the
effort for no more evidence, and the storekeeper who learns that lesson stops looking
at what they are photographing. More than one is allowed and never asked for; the
second shot is the damaged corner.

The scope is `RECEIPT_PHOTO::I-<indent_item_id>-<packageHash>`, on `doc_category`
beside the consignment (`C-`) and package (`P-`) scopes already there, for the same
reason they are: `sys_attachments` is one flat table for every module with no column
for it, and adding one is a platform change for a fact only this screen has (rule 4).
The item id comes FIRST and is the only half the server reads
(`service.ack_category_item`, anchored so `IMAGE-9` is never mistaken for line 9);
the package half is the screen's, so the picture is filed against the carton it was
taken in. The SERVER matches on the id alone; the SCREEN, since 2026-09-26, matches
the whole scope — an item split over two cartons of five is photographed, and its
codes matched, once per carton, because a photo taken while the first was open was
ticking the second off before anybody had opened it. The screen is the stricter of
the two, so the save can never refuse what the screen let through.

`acknowledge_receipt` refuses a receipt whose lines are not all photographed and
**names the ones that are not**; "1 item still needs a photo" on a delivery of eleven
sends somebody back through every carton to find out which. `add_receipt_attachment`
refuses an item scope naming a line that is not on this indent, for the same reason
it refuses a malformed package scope: proof filed where nobody can find it again.

What this replaced: **the package photo is no longer required** (`PhotoStrip
optional`) and the consignment photo says "(recommended)" out loud. A step whose
every task is optional is its own rail state (`StopState` `optional`, a dashed ring),
never "unfinished". The BILL is the delivery's, not a carton's: it is added once, on
the first consignment stop, unscoped, and every bill filed at any stop is listed there. Both are still
there and still worth taking — they are what a claim against a carrier is argued from
— but the gate moved onto the items, and a step that reads exactly like a required
one and is not is the reason somebody stops believing any of them.

On the screen it is `ItemProofStrip`, one per line in `PackageLineRow`: amber until
there is a picture, green after, with the shots themselves at thumbnail size and one
`capture="environment"` press that opens the rear camera on a phone.


### Pack hierarchies: one item, several ways to pack it, counted in one unit (2026-10-08)

A tablet is bought in strips of 10 and in strips of 15 at the same time. Each is a
**pack hierarchy** (`mst_pack_hierarchies`, "Strip of 10") whose **levels** are the
`mst_item_packaging` rungs that name it (Strip = 10 TAB → Box = 10 Strip → Carton =
12 Box). A pack never changes hierarchy — a tablet cannot leave a 10-strip for a
15-strip without a factory — so every document line names ONE hierarchy and a
**breakdown** inside it: "1 Carton + 10 Box + 20 Strip". Level 0 is LOOSE.

**Every quantity column still means base units.** PO, despatch, GRN, stock, ledger,
reservations, indents: unchanged. The breakdown (`pack_hierarchy_id` + `pack_breakdown`
JSON on PO, despatch-note, GRN, putaway and issue lines) is HOW those units are
bagged, and the server makes it add up — a client never states a pack size. Entries
are snapshotted (`name`, `size`, `hierarchy`), so a document reads the same after the
master is edited. The arithmetic is `shared/packing.py` (pure, mirrored by
`frontend/src/shared/packing/packing.ts`); the ladders come from
`shared/masters/packs.py`, two queries for any number of items.

Master rules, all PER HIERARCHY (`apply_item_packaging`): levels contiguous; a
container type at most once (across hierarchies it is fine — both go into a Box); one
default putaway unit. One default hierarchy per item. A rung's size cannot change, and
a rung or hierarchy cannot be retired, while live packs on the shelf use it.

**The flow, door by door:**

- **PO** — each line is described in a hierarchy (the buyer's choice, else the item's
  default in whole packs). `procurement/packing.sync_po_packing` runs on EVERY write
  that creates lines or moves a quantity (all three creation paths, amend, approver
  trim, revert); a trimmed line is rescaled in the same hierarchy.
- **Despatch note** — the supplier states packs; `despatched_qty` is their total.
  Other levels of the order's hierarchy are free. A DIFFERENT hierarchy is allowed,
  must carry `pack_change_reason`, goes PENDING (`PackChangeStatus`) and notifies the
  buyer on submit. The buyer answers on the PO (`/pos/{id}/pack-changes/...`,
  `po.pack_change`): ACCEPT rewrites the PO line's hierarchy, DECLINE tells the
  supplier why. Neither blocks the gate — goods at the gate are goods at the gate —
  but the receipt shows the answer.
- **GRN** — `warehouse/packing.receipt_line_packing`. Against a despatch-note line the
  packing is DECLARED: copied from the note, never from the client, and fixed. The
  count may only come up SHORT, level by level (`packing.assert_within`), and
  `received_qty` is the count's total. This runs BEFORE `_assert_po_fulfilment`, which
  must cap the counted quantity, not the typed one.
- **Putaway** — the hierarchy is the receipt's (fixed); the levels may change (a carton
  opened into boxes). `shelve` makes one `whs_handling_units` row per pack and links the
  units it placed (`whs_serial_numbers.handling_unit_id`). It runs BEFORE `move_stock`
  so the ledger row can carry `pack_text`.
- **Stock** — loose is NEVER stored: it is `total_qty` minus what the live packs hold.
  `pack_summary` serves "2 Carton + 3 Box + 14 loose TAB" to the Lots tab, Stock
  Balance and anything else (`POST /api/warehouse/packs/summary`, by `stk_balance` id).
  Packs claiming more than the balance (stock moved by a path that knows no packs) are
  capped on read and flagged `unreconciled`; `reconcile_key` puts the rows right.
- **Repack** (Lots tab, `stock.repack`, `packing.plan_repack`) — keeps every pack it can
  so codes survive, opens the rest, carves a pack shelved whole into its children,
  forms new parents bottom-up. Never the quantity, never the hierarchy. Not a stock
  movement: no ledger row; the audit row is the record.
- **Issue** — a pick may be stated in packs (its quantity is their total). After
  posting, `settle_issue` settles the packs off the units that actually left.

**Codes belong to the BASE UNIT, never to a pack (2026-10-22).** Every unit of a
code-tracked item is coded at putaway, exactly as before; a pack is only a labelled
container around units (`PK-…`), shown as packs everywhere and issued, counted and
coded per unit. `packing.codes_per_pack` is always False — the one switch every caller
asks. This REVERSED the 2026-10-08 "coded pack is an atom" rule: an atom could be
wrapped but never split, so most repacks of code-tracked stock were refused and any
part of a pack needed a break bulk at the issue desk. Do not bring it back.
`scripts.unatom_packs` (`--apply`) turned the live atoms into plain packs, keeping
their codes so labels already on cartons still scan. `break_bulk` and
`issue.break_bulk` remain in the schema and do nothing.

**An issue pick's QUANTITY is the truth; its packs describe it.** `issue_line_packing`
never changes `issued_qty`: packs that add up are kept, stale ones are worked out again
in the same hierarchy, a pick with none is stated in the item's default hierarchy.
`IssuePickPacking` keeps them in step on screen; "Change packing" changes the mix,
never the total.

**Downstream reads the issue line, derived on read** — no packing columns on the
consignment, outward QC or acknowledgement. `packing.issue_line_packs` gives a line's
packs for any quantity (its own when it is all of it, else whole packs of the same
hierarchy); `merge_breakdowns` adds several lines' up. A consignment stores one row
PER UNIT for a coded item, so its packs are served once per issue line as
`DispatchDetail.line_packs`, never per row. `_receipt_lines_packed` puts the sent packs
on a receiving point's GRN lines (one hierarchy per line, else left loose), so the
destination shelves the same cartons and its stock balance shows them.

**A lot may hold packs of several hierarchies at once.** The repack screen shows all
of them and repacks the one picked, over its own packs plus everything loose; the
others are untouched.

What fails SILENTLY if narrowed: `_claim_units` orders loose units first, then PART
packs, then pack by pack (packs are created smallest-first, so ids climb with size) —
order by plain id and an automatic pick opens a full pack while loose units stand
beside it.

Scenario tests: `shared/tests/test_packing.py` (pure), `warehouse/tests/
test_packing_shelf.py` and `procurement/tests/test_po_packing.py` (DB).

### Packaging by usage (2026-10-23)

Masters › Packaging has three sub-tabs: **Container Types** (`mst_packaging`),
**Item Packaging Variants** (ladders per item AND brand — `mst_pack_hierarchies.brand_id`,
NULL = "All brands"; the default ladder is per item + brand; moved off the item form)
and **Container Usage** (`mst_item_container_usage`, many-to-many: one row per item,
container type, usage — INDENT, PURCHASE, STORAGE, ISSUE, CONSUMPTION; package 0 =
loose). `packs.pack_options` decorates every ladder with its brand and every level with
its usages, so screens filter by usage from one read (`levelsFor`, `usage` prop on
`PackBreakdownEditor`). **A usage with nothing mapped behaves exactly as before** —
that is what keeps unconfigured items working; `scripts.setup_container_usage` seeds
only Storage (from the default putaway rung) and single-brand ladder brands.

Where packing may change, and where not:
- PO / supplier quote / despatch note: any PURCHASE container of any ladder of the
  item (`procurement.packing.assert_purchase_packs`, default `purchase_breakdown`).
- Putaway: FIXED to the STORAGE containers of the received ladder (`shelve` ignores
  the client's packs when Storage is mapped; `putaway_packing.packing_fixed`).
- Issue: stated in ISSUE containers; a different packing only when Storage ≠ Issue,
  inside the same ladder (`issue_line_packing`, `canRepackAtIssue`).
- Outward QC: read-only. Consignment: splits within one ladder (`splitting`).
  Stock Segregation › Lots: Repack hidden (`REPACK_ON_LOTS`).

**Codes follow the ISSUE container**, replacing "codes belong to the base unit" for
items issued in a container: `shelve` splits each storage pack down to the issue
level (`split_down`) and those packs carry the codes; `_place_unit_codes` mints no
per-unit code for such an item (`packs.issues_in_containers`), so its lots hold no
unit rows and the per-lot serial rule issues them by quantity. Changing an item's
Issue container fires `packs.ON_ISSUE_USAGE_CHANGED` → `recode_item`: every lot NOT
held by a document has its inner packs closed (codes retired, reason recorded) and
re-split at the new level; held lots are counted and left alone. Items issued loose
keep one code per base unit, exactly as before.

### The code tree: carton, box AND unit each carry a code (2026-10-27)

REVERSES the 2026-10-23 "codes follow the ISSUE container / no per-unit code" rule.
For a unit-tracked item (serial, IMEI, or asset / consumable code):

- **Putaway** (`packing.shelve`, `_units_tracked`) splits every Storage pack all the way
  down to level 1 — carton → its boxes → their strips — each its own
  `whs_handling_units` row and code, and `_place_unit_codes` mints a code for EVERY base
  unit (the `issues_in_containers` skip is gone). Units link to the innermost packs.
  Issue-level packs still get the item-format `…-BOX` code; the others `PK-…`. A label is
  queued for every pack made. Other items split only to their Issue container, as before.
- **`box_codes.needs_rebox` accepts the tree**: a pack below the Issue level INSIDE a box
  of that level is correct. Narrow it back and every issue save re-boxes the lot and
  throws the tree away (`test_code_tree.py`).
- **Masters rule** (`packs._assert_issue_within_storage`, mirrored on Container Usage):
  per hierarchy, every Issue level ≤ the SMALLEST Storage level.
- **Putaway screen**: "Received as" is now **Stored as** (the shelf packs); with Storage
  mapped the editor offers only those levels (`onlyLevels`), and space is measured on
  the Storage rung; with none mapped the screen WARNS (`storage_defined`) and never
  offers to define it — that is a master.
- **Scanning**: `scan()` resolves a pack code (`box_codes.scan_pack`) and a unit code
  (`scan_unit`) to live details — item, location, packs/units inside, batch, expiry,
  brand / variant / model, holder. Public label tokens gained kinds `h` (pack) and `u`
  (unit); a label's QR opens `/c/<token>` (read-only, no holder, no unit codes).
- **Labels** (`_label_rows`): parent first, children indented, each with `qr_token`; the
  sticker prints a Code128 barcode of the code AND the live-details QR.
- **Material Issue** (`PackagePickerModal`, replaces `BoxCodesModal`): the cartons at the
  pick's batch and location, "take N boxes" per carton (part-opened cartons first),
  codes auto-selected and swappable; a second Issue level nests (strips out of a box not
  taken whole). `box_sources` serves `parent_*`, `level`, every Issue level, and with
  `with_units` the serials inside — so a SERIAL/IMEI line of such an item picks packages
  first, then its unique numbers ONE BY ONE, by hand (scanned or tapped) — the
  packages only narrow the list, nothing is ever auto-selected for a serial or IMEI
  (still the per-unit serial path on the server).
  `hold_line` accepts a named code at ANY Issue level and never names a pack inside one
  already named.
- **Silent unit codes**: `hold_line` stamps the units inside the boxes with the line's
  marker; `_mark_serials` flips them, `_land_units` moves them, `land_packages` re-seats
  them in the same boxes at the destination. QC / consignment / acknowledgement still
  work by package (box lines are detected before any unit expansion); the codes surface
  again in the destination's stock balance.

Existing box-only stock is NOT converted (decided 2026-10-27); lots coded the old way
keep issuing by box with no unit rows.

### The package picker answers in a sentence; labels print per DOCUMENT (2026-10-28)

**Picker** (`PackagePickerModal`, rules in `warehouse/packPick.ts`, pure and tested):
it opens on a SUGGESTED pick (`suggestPick`: carton by carton, opened cartons first,
whole packs while they fit, the remainder out of ONE box — its strips when the item
has a second Issue level, part-opened boxes first) and states it in one sentence
(`pickSentence`, "Take 4 boxes + 5 strips from carton …0572"). Each carton is a grid
of box tiles, each tile a bar of its strips. What fails silently if undone: **`rollUp`
turns every strip of a box back into the box** — without it a carton read "0" while
its boxes had been emptied strip by strip. Serial / IMEI lines are two steps
(packages, then numbers) and the numbers are still NEVER auto-selected. The issue
line cell says the held mix in pack names (`heldMix`), and its packages count is
only editable as packages while every held pack is the same one — a mix of boxes and
strips is edited in base units (counting 45 strips as "45 boxes" and multiplying an
edit by the box size was the defect).

**Labels for a document** (`warehouse/issue_labels.py`, `DocLabelsDialog`):
`GET /issues/{id}/labels` — refused until `is_stock_posted` (part packs get codes AT
posting) — serves every pack the line issued (`line_boxes` plus consignment
`box_code`s, since landing clears the issue stamp), parent first with everything
inside each, the part pack cut at posting flagged `new_here`, and every asset /
consumable code. **Never a serial or an IMEI** (decided 2026-10-28: the maker's label
is on the goods). `GET /dispatches/{id}/received-labels` serves only rows with
`delivered_qty > 0` — what the site acknowledged, at what arrived. `…/printed` writes
an audit row and ticks any queued Box label it covered. Doors: the issue page (header
button + a banner right after posting), Labels & Printing › Issue labels, and the
acknowledgement page per consignment. The dialog picks whole document or chosen
items, package levels, codes, Barcode/QR/both, Code128/39, thermal-roll and A4
presets or a custom size, fields, text size and copies; settings and named presets
are per USER in the browser (`docLabels.ts`) — no table, by decision. `LabelSticker`
is the one sticker drawing, used by Box labels too.

**2026-11-02 reversals**: issue/receipt labels now print SERIAL and IMEI units too, but
only for an item tracked by them (`issue_labels._unit_rows`; an untracked unit with no
asset/consumable code is still skipped), each row carrying `serial_number` + `imei`.
The QR carries the details AS TEXT by default (`docLabels.qrDetailsText`, setting `qr`
DETAILS | LINK; Box labels has the same switch) so any phone camera shows them; the
signed `/c/<token>` link is the opt-in. Box labels is a cascade — warehouse → item →
batch → location (`GET /box-labels/facets`; `list_labels` takes `item_id`, `batch_id`,
`bin_id`, read off the PACK, 0 = none).

**Mixed Issue levels stay** (decided 2026-10-28): a line may hold 4 box codes + 5 strip
codes; codes are NOT forced to the smallest level. What changed is how they are SHOWN:

- `box_codes.pack_context` / `decorate_packs` serve each package's `path` (outermost
  first) and `inner` (packs still inside it — live ones, or for a pack that left, the
  ones closed at the SAME moment; a strip taken out earlier is not inside). Wired into
  `line_view` (issue line `box_codes`), the consignment source, both acknowledgement
  builders, `box_sources` (`path`) and the dispatch detail (`box_paths`).
- Outward QC and the receiving site (`PackageCheckModal`) draw the packages as
  carton › box › strip, keep/reject (arrived/missing) a whole group in one press (a
  receipt group asks to confirm), and check a kept box STRIP BY STRIP — those roll up
  into the box's own figure (`innerLost`), so the server contract is unchanged; every
  strip gone rejects the box whole. The consignment "Pick packages" groups the same
  way ("Put all N here" skips packages already in another carton). The packing-list
  print lists each carton's rows with their codes under carton › box.
- The issue picker is a drill-down (`buildTree` from `path`): top packs first, each
  level a sheet over the last inside ONE dialog, one history entry per level so the
  phone's back button closes one level (every entry is taken back off on close). Any
  Issue level can be ticked; a non-Issue pack only opens ("Take everything inside").
  Serial / IMEI lines get the units as the last level, still never auto-selected.
- Labels carry `path`; a carton (and an opened box) is printed once per document as a
  parent label on top (`context`, "Include parent labels", on by default). A part pack
  cut at posting is parented to the pack the shelf box sits in, so its label has a path.
- Empty shells: `boxes_at` never offers a pack holding 0, and `settle_on_post` closes
  every live pack of the item that holds nothing (`_close_empty_shells`).

### Unit codes travel INSIDE their packs, at every level (2026-10-28)

NA/104/2026-27/STO0002 (LIP→LIP, raised from an STR) delivered two strips with no
codes: every code at the source pointed at a box still standing at the central
warehouse, and everything that moves a pack moves only the units LINKED to it — so the
strips left, the codes stayed "available" at the source (more codes than stock), and
the receiving LIP got none. One code path serves LIP→LIP, MDP→MDP and WH→WH, for an
STR-driven issue and a direct STO alike, so it was every transfer of an item issued in
a container.

- `box_codes.seat_stray_units` seats a unit linked to a pack NOT standing at its own
  point (and a loose unit beyond what lies loose in its lot) into the live packs of its
  lot that hold fewer units than their contents, innermost first. Run by `hold_line`
  (before the boxes are held), `rebox_lot` (before boxes are cut) and `land_packages`
  (with `loosen_rest`). A unit a document reserved is never moved.
- **A box issued WHOLE keeps its tree** (`settle_on_post` restores `parent_id` after
  `_consume`, which clears it): its carton is its path, its strips stay linked to it.
  Closed packs are never counted as content — every reader of `parent_id` filters LIVE.
  Without this the 2026-10-28 grouping and strip checks only ever saw PART packs.
- **A package that arrives whole lands with what left inside it** (`_land_inside`:
  packs closed at the same `closed_at`, re-opened INSIDE at the destination, same
  codes). One that arrives short lands as one pack holding what arrived.
- `unlocated.place` moves the live packs at bin 0 with the stock and units — a transfer
  landing at a bin-managed warehouse otherwise left its boxes at no location.
- `hold_line`'s "not claimed by another document" test ANDs the prefixes (it ORed
  negations, which let any claimed unit through).
- A box line posting with fewer unit codes than it carries, on a lot that has codes, is
  logged (`_mark_serials`) — never silent again.
- A direct STO asking for more than the source has free is refused when raised and
  when approved (`inventory._assert_sto_stock`); it used to be approved and then
  strand at "To issue" because the issue draft failed inside the swallowed hook. The
  hook runners read the document number BEFORE running (a rollback expires the row and
  reading it after raised MissingGreenlet — a 500 for the approver).

History: `scripts.reseat_unit_codes` (preview; `--apply`) seats stray codes in place,
fills packages that landed short from the sender's codes BEYOND its stock (never one
still on its shelf), and lists lots still over. Tests: `warehouse/tests/
test_codes_travel.py` (LIP/MDP/WH, DB), `inventory/tests/test_sto_stock_check.py`.

### An item issued in a container is issued by the BOX (2026-10-26)

`warehouse/box_codes.py`. When Container Usage maps an ISSUE container, the issue line
names BOXES — one code per box (`whs_handling_units.hu_code`, item-format `…-BOX`) —
never one per base unit. A box is held by an issue line through
`whs_handling_units.held_by` (the same `Reserved for issue X line Y` marker a unit
carries) and `held_qty` (how much of it the line takes, NULL = all); migration
`c3e5a7b9d1f4`.

- **Save** (`hold_line`, from `_reserve_issue_serials`): named codes first (scanned,
  picked in `BoxCodesModal`, or the screen's echo; an OLD per-unit code finds its box),
  then an exact fill, whole boxes fullest first, then the smallest box covering the
  rest. The unit rows inside are stamped too, so posting moves the history with them.
  A code of this item that is no longer a box here (old container, consumed) is
  re-made, never refused. `codes_needed` = boxes; `issue_in_boxes`, `box_codes`,
  `container_note` are served per line.
- **Post** (`settle_on_post`, before `_mark_serials`): a whole box is CONSUMED under
  its code; PART of a box leaves as a NEW part box with a new code (label queued) and
  the shelf box KEEPS its code, holding less. A box line is never topped up with loose
  units (`_claim_issue_units`) and is exempt from the per-unit count checks.
- **Old stock** (per-unit codes from before the mapping): `scripts.setup_container_usage
  --apply` re-boxes every lot (`rebox_lot`): whole boxes, then ONE part box for the
  remainder; unit codes stay on their unit rows inside the box as hidden history.
  Checked per lot (stock, unit count, boxes ≤ stock), rolled back on any difference;
  lots held by an open issue are skipped and listed. Units linked to a box at another
  point are detached first.
- **Issue container changed later**: `packing.recode_item` re-boxes every lot no open
  ISSUE holds (an allocation's reserved quantity is no reason to wait); a lot an issue
  holds is re-cut when that issue is next saved (`ensure_issue_level`, refused while a
  DIFFERENT issue holds it), and an issue still holding old-container boxes may not
  submit or post (`check_line`).
- **Putaway**: `shelve` codes the issue-level boxes in item format and boxes the loose
  remainder as a part box.
- **Labels**: every new box code is queued in `whs_box_labels` (PUTAWAY, CONVERTED,
  RECODED, PART_BOX) and printed from Inventory › Labels & Printing › Box labels.
- **Downstream, by the PACKAGE** (migration `d5f7b9c1e3a6`). Outward QC: a package is
  kept or rejected whole, and units rejected out of a kept one are recorded against it
  (`whs_inspection_items.pack_rejections`); accepted = what the kept packages carry
  less those units, EXACTLY. `box_codes.packages_after_qc` is what each package
  carries on. Consignment: whole packages per carton, named in the row's
  `serial_numbers`, one `out_dispatch_items` row per package (`box_code`, quantity);
  a package in two cartons is refused; carton packs come from the packages
  (`carton_packs`). Acknowledgement: each carton lists its packages; the site marks
  them arrived / missing / short (`AcknowledgeLineIn.package_receipts`, code -> what
  arrived), validated against the line's packages and written onto the receipt
  remarks and audit. Screens: `PackageCheckModal` (shared, QC + receipt), the
  consignment "Pick packages" picker, and the issue's package-count Issue qty.

### Part packs: the size is a ceiling, not a rule (2026-10-11)

A level's size is the STANDARD — the most one pack holds. A carton of 600 may really
hold 500: a breakdown entry says so with `fill` ("1 Carton (500 of 600)", `qty` packs
each holding `fill`), and `base_of` is `sum(qty x held)`. On the shelf it is
`whs_handling_units.content_qty` (NULL = full); read it through `packing.held(hu)`,
never `pack_size` alone. Migration `c8e0a2b4d6f9`.

- **One line stays one line.** The remainder is a part pack INSIDE the line's packing,
  never a second document line — every per-line rule (PO received-by-line, indent
  "on order", the issue guards) keeps counting what it always counted.
- **Packing never changes an ordered quantity.** On the PO (form and detail) the
  quantity is typed; the hierarchy and level only describe it, the remainder as one
  part pack (`greedyWithPart`). `repack_po_line` refuses any breakdown that does not
  add up to the line.
- **Minimum fill** (`mst_item_packaging.min_fill_qty`, base units, never above the
  level's size). Refused where a pack is MADE — PO (`stamp_line`, `repack_po_line`),
  putaway (`shelve` with the storekeeper's packs), a repack's NEW part packs. Only
  warned where it is a fact — despatch note, GRN count (`packing.warnings`), and a
  putaway fed from such a count falls back to whole packs + loose.
- **Taking from a plain pack shrinks it in place** (`settle_issue`, `reconcile_key`
  via `_take_inside`): it stays the pack it was, every pack around it shrinks too, and
  one under its floor is flagged (`below_min` on `pack_summary` / `lot_packs`) until
  somebody repacks it. It is never broken up on its own. CODED packs (atoms) keep the
  break-bulk rule unchanged.
- **Repack** keeps a part pack only where the target names one of that level holding
  exactly that (`packing.split_target` → `plan_repack(partial=)`); otherwise it opens
  and is carved into the whole packs below it plus loose.
- Two part packs of one level on one line: warned, never refused.

On screen: `PackQty` is the quantity cell everywhere a line is packed (the packs, the
base quantity in the item's own UOM under them, and a Hierarchy button opening
`HierarchyLadder`); `PackBreakdownEditor` lists part packs under the tiles. Every lot
on Stock Segregation > Lots carries Repack (amber when a pack is under its floor). The
supplier portal's Profile > Packing tab (`GET /api/supplier/items/packing`) lists the
hierarchies of the vendor's own mapped items only, scoped on the token.

### The outward leg (doc Phase D+E), under Logistics

Logistics runs the whole outward leg, in the order it happens:

```
Consignments → Dispatch → Shipments → Provider Selection → Activity Ledger
```

**Consignments is the WAREHOUSE's document** (`out_dispatches`) and its own screen,
served at `/logistics/consignments` and re-exported from `modules/warehouse`, which
still owns the implementation. `/warehouse/consignments` renders the same component
inside the warehouse rail; nothing of the warehouse's is touched.

**The warehouse's own Dispatch door is retired** (2026-08-21). `/warehouse/dispatch/*`
was a rival lifecycle on the same table — create, submit, approve, packages, gate out
— and `gate_out` sets DISPATCHED without ever raising a transport request, so a load
left with no carrier, no freight, no LR and nothing in the activity ledger. 26 of the
30 consignments on the road went out that way. The screens are no longer rendered
(`Dispatch.tsx`, `DispatchForm.tsx` stay on disk, unimported), every `/warehouse/
dispatch/*` path redirects into `/logistics/*`, and `wh_consignments` / `wh_dispatch`
are in `page_registry.RETIRED_PAGES` — `is_active = 0`, grants kept, so an admin can
put them back. `/api/warehouse/dispatches/*` stays registered: existing rows must
still be readable, and the gate pass still prints from
`/warehouse/dispatches/{id}/print`. `_apply_gate_out` was always shared with the
logistics release hook, so the stock side never had two copies.

**Dispatch** (`DispatchPage.tsx`, the queue → `DispatchConfirmPage.tsx`, the press →
`POST /api/transport/dispatch-consignment`) is the one decision the floor makes: how
does this consignment travel, and with whom. Pick the consignment, write the gate
pass, pick the mode and the provider from the carrier vendors, press once — the
transport request is raised, filled in from the packing list and sent on. THIRD_PARTY
lands in that provider's portal for a price; every other mode is settled on the spot
and goes straight to READY. The desk accepts the price (`/accept-quote`) or sends it
back for another (`/ask-revised-quote`). Accepting is our half only: it lands on
`AWAITING_CARRIER` and the provider's own yes — their portal, or the desk recording
one via `/carrier-confirm` — makes it READY, because a price quoted for a lane is not
a promise of a vehicle on the day. No second APPROVAL, though: the consignment was
already approved and released by the warehouse, and approving the SPEND is the award.

The providers that fill that dropdown are `mst_vendors` rows of a carrier type, kept
on **Settings > Logistics Vendors** (`/settings/logistics-vendors`,
`/api/logistics-vendors`, `logistics/partners.py`). One screen: name the partner and
issue their portal login in the same press, because a partner with no account cannot
answer the quote request THIRD_PARTY exists to send them. Every route refuses a vendor
row that is not a carrier, so the logistics desk's permission can never reach a
material supplier's record or password. The account itself is procurement's
(`ensure_vendor_account`) — there is one kind of vendor login, and a carrier IS a
vendor.

The confirm screen (`/logistics/dispatch/new?consignment_id=`) is where BOTH front
doors land — the queue's Dispatch button and a packed consignment's own Confirm
dispatch — so the decision is built once. A logistics day never crosses into the
warehouse module: `ConsignmentForm` reads which door it was opened from and keeps
every route it pushes on that side, because hardcoded `/warehouse/...` links handed
the logistics desk over to the warehouse module halfway through the flow.

**Shipments** is logistics' own document (`lgs_transport_requests`) and carries the
leg that moves a consignment. The screen is **Shipments** on `/logistics/shipments`
(2026-08-21): a row stops being a "transport request" the moment it is awarded and
spends the rest of its life as a load on a truck, which is what the register lists —
lane, load, LR/docket, freight, and the queues from DRAFT through CLOSED. Only the
USER-FACING name moved. The page code (`logistics_transport`), the permission codes
(`transport.*`), the table, `tr_no` and the `TR-` prefix are unchanged, so every grant
already issued still resolves; `sync_pages` refreshes an existing row's path and name
on the next start, and `/logistics/transport/*` redirects with its tail intact because
the approvals inbox deep-links straight at a leg:

```
TR  DRAFT → PENDING_APPROVAL → QUOTING* → AWAITING_CARRIER* → READY
    → IN_TRANSIT → DELIVERED → ACKNOWLEDGED → CLOSED         (* THIRD_PARTY only)
```

- The consignment link is `lgs_transport_requests.dispatch_id` plus a snapshot of its
  number. Logistics' BACKEND never touches `out_dispatches` — warehouse sits after
  logistics in the import chain (rule 5) — so the transport form reads the consignment
  over HTTP (`/api/warehouse/consignments`) and prefills its lines from the packing
  list, counting each carton once.
- **An award is an offer.** A won tender goes to `AWAITING_CARRIER` and only the
  carrier accepting it (their portal, or a desk confirmation recorded as one) makes it
  `READY`. A decline unwinds the award, marks that quote DECLINED, puts every other
  quote back to SUBMITTED and returns the shipment to the tender. The single-provider
  dispatch path (`accept_quote`) lands on the same rung for the same reason — the two
  differ in whether there was a tender, never in whether the carrier gets a say.
- **Delivered is the carrier's word; acknowledged is the site's.** A carrier can never
  set `ACKNOWLEDGED` — the receiving site signs, and SHORT/DAMAGED raises a claim on
  the same shipment timeline (`lgs_shipment_events`), which the Activity Ledger reads.
- **The Activity Ledger replaced Shipment Tracking and Exceptions** (2026-08-19).
  Those two each drew ONE slice of the same trail — where is it now, what went wrong —
  so a desk chasing a consignment read half the story on one tab and half on another,
  and neither said who awarded the job, at what price, or when the carrier agreed to
  it. `transport.activity_ledger` (`GET /api/transport/activity`) unions the four
  places a logistics event is ALREADY recorded — the request header, `wf_actions` for
  both doc types, `lgs_carrier_quotes` and `lgs_shipment_events` — so nothing is
  written for the ledger's benefit and it cannot show an event the documents do not
  carry. `?dispatch_id=` scopes it to one consignment's trail, which is how the
  Dispatch queue opens it per row. The wording of an event and the rung it puts the
  shipment on are SERVED from `enums.ACTIVITY_META` (`/activity-types` feeds the
  filter), never mapped in the screen. Closing a claim moved onto the claim itself,
  in `ShipmentTimeline` — a ledger is a record, not a work queue. Both retired paths
  redirect to `/logistics/activity`; `c5d6e7f8a9b2` parks their menu rows, and
  `page.logistics_activity.view` inherits its grants from
  `page.logistics_tracking.view` so the desk that worked the board keeps the screen
  that replaced it.
- The stepper and the mode rules are SERVED (`/api/transport/flow`, `/modes`), never
  duplicated in the screen.
- The carrier portal is the vendor account (`/carrier/*`, served under `/api/supplier`
  so the shared axios client attaches the vendor token; also mounted at `/api/carrier`).
  Every function takes the carrier id from the token, and past the award only the
  winner can WRITE the shipment. **Losing a tender is an answer, and the portal gives
  it**: `_carrier_scope(..., lost=True)` is a second, read-only scope — a request past
  QUOTING, carrying a quote of theirs, awarded to somebody else — served as its own
  queue (`?status=NOT_AWARDED`, plus `not_awarded` on the summary) and never mixed into
  the live ones, so an unawarded shipment can't surface under "collect". It reads over
  `CARRIER_OUTCOME_STATUSES`, which is the live set plus CLOSED: closing ends the
  WINNER's work, but to the carrier who lost it closed is the final answer, and most
  tenders end there — leaving it out was the whole queue coming up empty. Rows on it are
  redacted to `WINNER_ONLY_FIELDS` on a detached schema: the loser keeps the lane, the
  load and their own quote, and is shown neither the winning price nor the carrier nor
  the tracking. Which of outbid / declined / never-priced it was comes from THEIR quote
  status, because past the award the shipment's status describes another carrier's
  truck. Before this the shipment simply vanished off their board with nothing said —
  and the "you won this shipment" panel keyed on AWAITING_CARRIER alone, so it drew for
  the loser too.

### Multi-drop trips: one truck, many consignments, signed stop by stop (2026-09-27)

Ten consignments packed at the central warehouse used to leave as ten dispatches. The
**Smart Load Planner** (`/logistics/load-planner`, `warehouse/trips.py`) groups the
ones that share a road onto one vehicle. **A trip is ONE ordinary shipment**
(`lgs_transport_requests`, `source_type = TRIP`, `source_id` = the trip) that carries
several consignments; `lgs_consolidated_trips` / `_stops` / `_consignments` add only
what a single leg cannot say — which consignment comes off at which stop, and whether
THAT site has signed. Mode, tender, award, carrier portal, gate pass, LR, freight and
claims are the shipment's, unchanged: plan → the SAME Dispatch confirm screen
(`?tr_id=`, where Plan trip lands) → the SAME Provider Selection and release press →
per-stop delivery on the SHIPMENT page (`TripStopsPanel`, once it has left the gate) →
each site signs its own consignment on its own Acknowledgements screen → the trip
closes itself. The trip page (`/logistics/load-planner/trips/:id`) is a read-only
status view — one sentence, the map, the stops — and every press on it hands over to
that flow (2026-09-28).

- **The recommendation is savings-first and explains itself.** Each round every far
  consignment is tried as the anchor of a trip, and the one saving the most km is
  committed. A stop joins only if it fits the vehicle, costs less than its own truck,
  is a small detour NEXT TO THAT TRUCK (`_on_the_way` — per drop, or Guntur rides the
  Visakhapatnam truck because 60 km is small next to a 400 km run), and keeps the whole
  run inside the detour allowance. Every number is a policy value in
  `logistics.trip_planner.*` (`sys_settings`), overridable per run; distances are
  ESTIMATED road km (haversine × road factor) and labelled so.
- **What fails silently if narrowed:** a consignment on an ACTIVE trip is refused a
  dispatch of its own (`dispatch_consignment`) and a cancel (`cancel_dispatch`); a
  trip's shipment is never signed for as a whole (`acknowledge_tr`); stop and trip
  status are ROLLED UP from `out_dispatches.status` (`_roll_up`, `_reconcile`, run on
  every read of the console and from both acknowledgement doors —
  `_sign_transport_for_indent` and `_apply_dispatch_acknowledgement`), never set by
  hand; `for_consignments` answers a trip consignment with the TRIP's shipment, which
  is what keeps every "does this have transport" screen honest without knowing trips.
- **Hooks, not imports** (rule 5): `ON_RELEASE` gates every consignment out through
  `_apply_gate_out`; `BEFORE_RELEASE` holds the truck if any consignment is no longer
  ready; `ON_DELIVER` settles stops still on the truck when the carrier reports the
  whole run delivered; `ON_CANCEL` returns the consignments to the queue.
- **The map** (`ApMap3D`, `apGeo.ts`) draws over its own projection — no tiles, no
  WebGL, no third party. A 2D canvas paints the base map (`apMapCanvas.ts`: the state
  as a slab with SRTM relief, the 26 districts of 2022, rivers and reservoirs, the sea
  and the neighbouring states, the stocking points, decluttered place names); SVG above
  it carries only what is clicked or animated (routes, stops, pins, the origin). The
  base layers are `apMapData.ts`, GENERATED offline from open data (district GeoJSON,
  geoBoundaries, OpenStreetMap, SRTM) and loaded lazily by `apTerrain.loadMapLayers`;
  `apGeo.ts` keeps only the 2,635-vertex outline (Yanam cut out) because `insideAp`
  runs on any screen. Two things fail SILENTLY if undone: while the camera moves the
  canvas steps its quality DOWN only when frames measurably cost too much (and back up
  when they are cheap), with one full frame once it settles — a fixed downscale blurred
  every turn on machines that could draw it sharp (2026-09-28) — and every layer
  is batched into one path per colour — per-feature fills were most of a frame.
  The quality rule is `mapQuality.ts` (2026-09-29): during an ORBIT or a glide it reads
  the frame-to-frame interval, not only `drawMap`'s own time, because the SVG layer,
  its filters and the backdrop blurs are most of an orbit's frame and timing drawMap
  alone never stepped a slow laptop down. It decides on smoothed figures over several
  frames (one GC pause used to flip it), and the level is learned once per session.
  Orbit speed is per millisecond, never per frame. An orbit or glide counts as
  MOVING however slow its frames are, its slow gaps are measured rather than dropped,
  and the settle timer waits for it to end — judged by the frame gap alone, one frame
  over 180 ms was drawn as a still (full quality, every effect on) and the orbit
  locked there (2026-09-29). A quality level draws LESS (coarser relief, then no
  contours or scanlines, then no faint river halos or dashed sea rings) and never at a
  lower canvas resolution: the 75%/half-resolution levels were the blur while turning. While moving, the coast light, the
  sweep, SVG glows and backdrop blurs are switched off (`inMotion`).
  A stocking point with no coordinates is matched once against
  the offline GeoNames gazetteer; an ambiguous one is NEVER guessed and is pinned on
  the map instead (`PUT /trip-planner/points/{id}/location`, `master.location.manage`).
  Both central warehouses were unresolved on 2026-09-27 — nothing plans from an origin
  that is not on the map.

**Two doors onto one manifest: Suggested and Build my own** (2026-09-28). The
planner's right panel is a switch. SUGGESTED (`PlannerSuggestions`) is one card per
truck — route as place chips, one line of facts, one fill bar — plus a single
collapsed "Not in a suggested trip" list. BUILD MY OWN (`RouteComposer`) is the route
in driving order: origin, then each stop the desk adds, dragged into place with
framer-motion `Reorder` (committed on drag END, so the server measures once per
decision). Both edit the same `selection` + `stopOrder` through
`components/plannerRoute.ts`, and a map beam is the same edit. What fails silently if
undone: the builder sends its order IN FULL as `stop_order` — a partial order is
topped up with the optimised one, so the server would measure a route nobody
arranged. `evaluate` serves `next_stops` (`trips.next_stop_options`, one row per
PLACE, measured from the LAST stop — appending is what a person building a route does,
so `suggest_additions`' cheapest-insertion figure is the wrong number there) and
`optimal_order` / `optimal_distance_km` / `order_is_optimal`, which the screen OFFERS
and never applies: the desk may know the road is closed. Stops are read by
`destination_place` (`trips.place_name`, the village `geocoding.locality_from_warehouse`
already extracts — "Badangi", not "AP-104-MMU-Badangi-AP39UH4792 - LIP"); the full name
and code stay beside it.

**Road km, volume, carrier stops and the requester's view** (2026-09-27, later the
same day; migration `f4c6e8a0b2d4`):

- **Distances come from `logistics/routing.py`.** An OSRM server (`ROUTING_OSRM_URL`,
  optional, `.env`) answers `/table` for every pair a plan needs; answers are cached in
  `lgs_road_distances` (five-decimal coordinate keys, so a re-pinned point is a new
  pair), written in a session of their OWN because `create_trip` holds row locks.
  Missing pairs are estimated — straight line × a factor CALIBRATED from routed pairs
  when there are 20+, the site's factor otherwise — and a per-process breaker stops a
  dead service being waited on twice. Every plan and trip carries `distance_basis`
  (ROAD / MIXED / ESTIMATE). Nothing here may fail a request; a `null` in the table is
  left missing, never cached as 0 km. `_drops` returns the matrix and takes one back:
  a second build in the same transaction reads the cache through a stale snapshot.
- **Load is weight AND volume, each with its basis** (`trips.measure_consignment`):
  WEIGHED/MEASURED (every package), ESTIMATED (items' packing ladders), ASSUMED
  (packages × `default_package_kg/_cbm`), or none. **Only firm figures refuse a trip**
  (`evaluate_trip` → `blockers`); estimates warn. The planner's own grouping uses the
  whole figure, so it never proposes a truck its numbers say is over. The desk can
  weigh and measure cartons from the planner (`PUT /trip-planner/consignments/{id}/
  measurements`, `dispatch.create`), refused once the consignment is on a trip.
- **The carrier reports stops one by one** (`POST /api/supplier/transport/{id}/stops/
  {stop}/deliver`). Logistics cannot touch consignments, so it goes through
  `hooks.STOP_DELIVERERS` → `trips.carrier_stop_delivered` → `_deliver_stop`, the same
  core as the desk's press. `carrier_deliver` on a trip with more than one stop left is
  REFUSED — one press for the whole run is the defect this replaced. Stops record
  `delivered_via` (DESK/CARRIER), their own `pod_url` (http(s) only, validated in the
  schema — it is rendered as a link) and a snapshotted gate contact.
- **The requester sees their own stop** (`transport.trip_raiser_view`): the leg's
  `status` is THEIR consignment's, not the truck's; `stops_before_yours`; other sites'
  stop events are filtered out. `TripDeliveryCard` on the indent, the stepper caption
  and the acknowledgement slip all read it (`indents/components/tripLeg.ts`). Trip legs
  on the acknowledgement screen are keyed `trip-<trip>-<dispatch>` — one trip shipment
  can carry two of an indent's consignments, and sharing `tr_id` would cross-file photos.
- **The gazetteer respects the district** (`geocoding.py`, `GAZETTEER_VERSION`). HCM's
  2022+ districts map onto GeoNames' mixed schemes (`DISTRICT_ACCEPTS`); a candidate
  outside the office's district is never auto-accepted; transliterations are folded
  (`phonetic_key`); the GeoNames POSTAL directory is a second source (a postcode
  centroid is offered, never applied); same-named places >15 km apart are refused
  unless one is clearly better attested. The old matcher ignored the district when
  nothing matched inside it and placed some points 300–500 km off, so a version bump
  RE-CHECKS earlier automatic matches too: moved when today's answer is confident,
  kept if still plausible in-district, withdrawn otherwise. MANUAL pins are never
  touched. Matching runs in a worker thread. Unresolved points get ranked candidates
  to confirm with one press (`GET /trip-planner/points/{id}/candidates`).
- **The settled map travels in git** (2026-09-29). Matching depends on each machine's
  HCM mirror and GeoNames files, so two checkouts of one commit drew 849 and 819 points.
  `warehouse/map_points.json` (written by `scripts.export_map_points`, keyed by the
  derived `LIP-/MDP-/WH-<office_id>` code) fills every UNPLACED point on each map read,
  before and after matching — never over a MANUAL pin or HCM GPS. Re-export after
  pinning or confirming points, and commit the file.
- **HCM's own GPS and mandal** (2026-09-28). HCM offices carry `latitude`/`longitude`,
  `location` (village) and `mandal_name` in `raw` — read through
  `hcm.mappers.office_geo`, never a new column. Order of trust for a stocking point:
  MANUAL pin > **HCM** (`coordinate_source = "HCM"`, applied by
  `inventory.locations.apply_hcm_coordinates` on every sync AND every map read; refused
  outside AP, a lat/lon swap corrected, cleared back to name matching if HCM withdraws
  it) > GEONAMES_LOCALITY. Only 1 of 983 offices had GPS on 2026-09-28 — asking HCM to
  fill it is the real fix. The matcher searches HCM's village first and weighs the
  mandal: the gazetteer records one for ~98% of AP places (ADM3), the postal
  directory's "taluk" is often the division or district town, so a POSTAL mandal only
  ever counts FOR a match, never against it. A mandal match crosses a district line
  only within `BORDER_KM` of it (mandal names repeat across districts — Gudur is in
  Kurnool and Tirupati). A near-spelling or an initials-stripped name whose GAZETTEER
  mandal contradicts HCM's is refused (Angara is not Dangara). HCM's mandal field has
  junk ("BACKUP"), treated as no mandal.

**What the merge into `qa` changed** (2026-08-17), on top of the branch as delivered:

- **One Alembic head again.** The logistics branch carried its own mergepoint
  (`b2d3e4f5a6c7`), cut when the procurement branch still ended at `f2a3b4c5d6e8`;
  that branch has since grown to `c4d5e6f7a8b0`, so the two sides were two heads and
  `alembic upgrade head` refused to run at all. `a9b8c7d6e5f4` joins them. No schema
  of its own.
- **The one-press dispatch asks the ladder.** `dispatch_consignment` skipped approval
  outright. It now calls `ladder.find_ladder` first: nothing configured (every project
  today) and it lands exactly where it did before, straight to QUOTING or READY. A
  configured TRANSPORT_REQUEST ladder is honoured. It does NOT call `engine.start`
  unconditionally — with nothing configured the engine climbs the raiser's reporting
  line, which would have put every dispatch into a stranger's queue.
- **The logistics pages are in `PAGE_VIEW_CODES`.** They were being invented by
  `sync_pages`, which grants Admin and nothing else and never revisits the row. Now
  catalogued, so `page.logistics_acknowledgements.view` inherits from
  `page.logistics_tracking.view` — the new screen lands with the desk that already
  works Tracking, matching `transport.acknowledge` inheriting `transport.track`.
  `settings_logistics_vendors` stays Admin-only on purpose: it mints an outside login,
  and the Dispatch dropdown reads carrier names from `transport.view` instead.
- **`sync_permission_labels` runs BEFORE `sync_pages`** in `main.py` for that to work:
  whichever runs first creates the row, and only the first of the two honours
  `INHERITS_GRANTS_FROM`.
- **The rank abbreviation map in `IndentStatusBadge` was taken back out.** RM/DM/OE/
  SPH/COO hardcoded in the frontend is wrong twice — the rungs are HCM role ids that a
  cutover re-keys, and an admin picks them per project on Approvals Config — and it hid
  the approver's name behind their rank.
- Still true after the merge: the `/logistics/consignments` screens read
  `/api/warehouse/consignments`, which is guarded by `dispatch.view`. A Logistics job
  profile needs `dispatch.view` (and `dispatch.create` to edit one) on top of the
  `transport.*` codes. That is unchanged by this work, not introduced by it.

---

## Running at scale, and the attachment rule (2026-09-03)

Three read-only reviews (load rating, field readiness, security) rated the system at
roughly **50–120 concurrent users against a target of 1,000–2,000**. The domain logic,
the indexing, the workflow engine and the row-locked stock paths were not the problem;
everything AROUND them was. What changed:

**A file belongs to a document, and every route must say which.** `sys_attachments` is
one table keyed by `(entity_type, entity_id)` — a soft key nothing enforces — so a
route taking a bare `attachment_id` was acting on the whole store. Warehouse's
`DELETE /attachments/{id}` and indents' `DELETE /receipt-attachments/{id}` would delete
any file in the system, and warehouse's `POST /attachments` filed bytes wherever its
form fields said. `attachments.delete_attachment` now REFUSES to run without a stated
`entity_type` (keyword-only, no default), so a new route cannot forget;
`require_attachment` returns the row so the caller can then run its own module's
visibility check on `row.entity_id`. Uploads are whitelisted by extension AND by the
file's own leading bytes — `content_type` is written by the client — and the 20 MB cap
is enforced WHILE the bytes stream to disk. `.svg` and `.html` are refused for the same
reason `.exe` is: served back from our own origin they are stored XSS.

**bcrypt never runs on the event loop.** `hash_password_async` / `verify_password_async`
are what request handlers call; the sync pair stays for scripts and tests. A `verify`
called from an `async def` stopped the whole application for 250 ms, which capped the
system at about four sign-ins per second — a shift change could not get through.

**One process runs the schedulers.** `RUN_SCHEDULERS` is true on exactly one
single-replica `worker` container and false on every web worker. Two schedulers means
two concurrent HCM syncs writing the same mirror tables and every reminder delivered
twice to a real person. Do not start APScheduler from a web worker.

**Shared state lives in Redis, and Redis is optional.** `core/cache.py` carries the
permission cache, the integrations rate limiter and the login throttle. With
`REDIS_URL` unset every one of them falls back to a per-process dict with the same
semantics, so development needs nothing installed — but a per-process limiter
multiplies the configured ceiling by the worker count, which is why more than one
worker requires it. Nothing in `cache.py` may fail a request; `allow()` is the one
deliberate exception, and it fails closed.

**The permission cache TTL is a security parameter.** `get_user_permissions` now
caches across requests, which removes most of the database traffic — every
authenticated request re-derived the set in 4–6 queries. That TTL is now the lag
between an admin revoking a grant and the revocation biting, so keep
`PERMISSION_CACHE_SECONDS` under 15 minutes. A write to any grant model drops the
whole prefix through the existing `after_flush` hook; the TTL is only the backstop.

**Sized from the environment, not from code.** `DB_POOL_SIZE`/`DB_MAX_OVERFLOW` default
to the development 5+5 (several developers share one MySQL capped at 151) and
production sets 20+10. The pool is PER WORKER, so
`WEB_CONCURRENCY × BACKEND_REPLICAS × (size + overflow)` must stay under the server's
`max_connections` — `deploy/mysql.cnf` raises it to 500 and sets the buffer pool, the
slow query log and a 30 s statement timeout.

**Login is throttled twice.** Per account (`failed_attempts`/`locked_until` — columns
that had existed since the beginning with nothing incrementing them) and per address
(`core/throttle.py`, plus nginx `limit_req`). The lock is checked BEFORE the hash, so a
locked account stops costing a bcrypt per attempt.

**There is a backup.** `deploy/backup.sh` in the `backup` service. Set
`BACKUP_HOST_DIR` to off-host storage — the default named volume sits on the same
machine as the database it protects.

**There are metrics.** `METRICS_ENABLED` exposes per-endpoint latency and a
connection-pool gauge on `/metrics`, which nginx deliberately does not proxy.

Still open, in payoff order: route-level `React.lazy` (one 2.7 MB chunk), the Home
dashboard's per-item query loop, synchronous Excel export on the event loop, a job
queue for exports/imports/mail/webhooks, and a load test against a production-sized
dataset — the numbers above are derived from code, not measured.

---

## How much one request may carry (2026-09-03)

`app/shared/limits.py`. Ninety-five request-body list fields had no maximum length —
indent lines, allocation and issue batches, serial and IMEI lists, workflow stages,
every `*_ids` selection. A resilience review traced a crash to it: a quantity of
200,000–300,000 is one harmless `NUMERIC(16,3)` write, but a SERIAL-TRACKED line
expands it into that many individual unit records (`_claim_units`, `_land_units`,
`_ship_units`, `_mark_serials` all call `int(quantity)` and work per unit), so one
document locks hundreds of thousands of rows in a single request, holds the pool and
runs past nginx's 60-second read timeout. The screen dies and the user cannot tell
whether it worked.

The caps: 500 document lines, 500 batch ids, 200 whole documents in one batch, 1,000
serials per line, **5,000 serials per request** and 100 configuration entries. The
last one is the load-bearing check — the per-line cap alone still permits 500 × 1,000
with every individual line legal, so `assert_serial_budget` counts the whole request
in a `model_validator` on the six warehouse schemas that nest serial lines.

**These are REQUEST limits, not business limits.** A site that genuinely needs to
issue 50,000 serials uploads a manifest and lets a worker process it in chunks.
Raising a number in `limits.py` to make a screen work is almost always the wrong fix —
the right one is the durable job queue that is still outstanding
(`docs/09_CAPACITY_BACKLOG.md`).

---

## Non-negotiable rules

1. Every module = same 5 files: `models.py schemas.py service.py router.py tests/`.
2. ALL business logic in `service.py`. Routers are 3–5 lines, no `if`.
3. Never a raw status string — always the enum from `app/shared/enums.py`.
4. Only the lead edits `core/`, `shared/`, `platform/`.
5. Imports one way: modules → platform → shared → core. Modules may import
   earlier modules in the chain, never later. The chain is:
   `inventory → indents → procurement → logistics → warehouse → returns`.
   `integrations` sits outside the chain with `reports`: it reads every module
   and nothing reads it back.
6. Every endpoint has `Depends(require_permission("<code>"))`. Hiding a button is
   not security — the backend check is. Permission codes live only in
   `platform/rbac/permissions.py`; never invent one inline.
7. Physical stock changes ONLY through `inventory.service.move_stock()`, which
   always writes a `stk_ledger` row. Reservation columns (`available_qty` <->
   `reserved_qty`) change ONLY through `inventory.allocation`. Nothing else
   assigns to `stk_balance`. `stk_ledger` is append-only. Reserving is not a
   movement: `total_qty` is untouched and no ledger row is written.
8. Approvals ONLY through `platform/workflow/engine.py` (`start`, `act`,
   `current_approvers`, `pending_for_user`, `history`). No approval logic in a
   module. Engine owns the chain; the module owns the document status.
   Configuration must never strand a document: a missing workflow, a stage that
   resolves to nobody, and a missing `sys_doc_series` row all fall back
   (`platform/workflow/fallback.py`, `shared/numbering.py`) and log loudly.
   Who approves is configured per project per document type as a **ladder**
   (`platform/workflow/ladder.py`, Settings > Approvals Config). A ladder rung is a
   RANK — `hcm_positions.role_id`, HCM's org role — not a position and not a person.
   The approver is found at submit time by climbing the raiser's own
   `parent_position_id` chain and keeping the ancestors whose rank is switched on, so
   a five-region project routes each request to its own Regional Manager. The result
   is frozen onto `wf_instances.resolved_chain`, so editing a ladder never moves a
   document already in approval. No ladder for a project → the company-wide one → the
   old fallback. Not `level_id` (COO and SPH share a band) and not
   `hcm_positions.project_id` (empty in the live mirror — the project is on the
   employee).
9. Every state change: load → validate current status → change → write audit
   row → commit. Never delete a `wf_actions` row.
10. Async everywhere. `hcm_*` tables are READ-ONLY — written only by
    `platform/hcm/sync.py`. Every HCM field name lives only in `hcm/mappers.py`.
    Soft FKs (indexed, unconstrained) to `hcm_*`; hard FKs with CASCADE within a
    module and to `mst_*`. Snapshot display fields (name/code) at creation, never
    updated by sync. Never fetch bank/salary/EPFO/health data from HCM.
11. Lists always paginated: `{items, total, page, size}`. Errors: raise
    `AppException` subclasses → one shape `{success:false, error}`.
12. Frontend: each module has `api.ts types.ts pages/ components/ tests/` and mirrors
    a backend module. All HTTP through `src/shared/api/client.ts`. Every list screen
    uses `<ResponsiveList>` (table desktop, cards <768px). `<Can do="code">` for UX
    gating. 44px tap targets.
13. **No hardcoded config or secrets.** DB URL, SECRET_KEY, HCM base URL + key come
    only from `backend/.env` (required, no code defaults). Frontend API host comes
    from `VITE_API_URL` / `VITE_API_PROXY`, never a literal in code. No credentials,
    hosts, or keys baked into source. (Enums, permission codes, status maps are
    intentional constants, not config.)
14. **Capacity and Occupancy, in HANDLING UNITS** (`modules/warehouse/capacity.py`).
    A bin holds packs, not a puddle of cubic metres: space is
    `ceil(qty / units per pack) x volume of one pack`, measured at a rung of the item's
    own ladder (`mst_item_packaging`), because half a case still occupies a case's
    footprint. `mst_items` carries NO dimensions and no unit volume — `qty x
    volume_per_each` reports a full bin as nearly empty and was removed for it
    (`b8e4f1c7a2d9`).
    A location is checked on **four independent gates** — cube (derated by its void
    factor), payload against GROSS weight, the bounding box (does one unit physically
    enter it), and the discrete limit ("one euro-pallet, or four totes"), stated or
    slotted. Passing three and failing one is failing.
    Occupancy is **read, never stored** — computed on demand from stock through each
    item's default putaway unit, so a putaway, an issue or a correction changes the
    answer by existing. Capacity **warns, never blocks**: the goods are on the floor
    whether or not the master data says they fit, and refusing only means stock sits in
    a bin nobody wrote down. Every verdict's wording is SERVED (`status`, `headline`,
    `detail`, and each gate's own sentence), never composed in a screen.
    An unmeasured pack has NO volume, not zero — zero reads as "there is room".
    **Stock sits wherever it was put down, at any rung of the tree** (2026-09-04).
    `confirm_putaway` takes a floor, a lane, a rack, a shelf or a bay; only `is_active`
    and "in this warehouse" are checked. Refusing anything above a BIN never stopped a
    pallet of drums standing at the end of a lane, or a delivery landing before its bay
    was built — it only stopped the system being told, and stock nobody wrote down is
    worse than stock in the wrong shape of location. The four gates still measure
    whatever was chosen, and still warn rather than block. Movement and material-issue
    locations follow the same rule, or stock that CAN be put on a rack could never be
    taken off one; `_apply_issue_lines` validates the LOCATION (exists, this warehouse,
    active) and never its rung.
    **Nothing suggests a location.** `_suggest_bin`, `suggested_bins`,
    `GET /putaways/{id}/suggested-bins`, `capacity.suggestion_fit` and
    `SUGGESTION_RANK` are gone, and a task is raised with no bin on it
    (`putaway_type` MANUAL, `suggested_bin_id` NULL). A shortlist of eight ranked bays
    only makes sense while a putaway can go nowhere else; in front of somebody who may
    correctly choose any of nine hundred locations it is a wrong answer with an
    ordering on it. `whs_warehouse_items.suggested_bin_id` stays on the table and is
    still read back, so tasks raised before this keep the only record of where they
    were sent.
    **Every storage location carries a cube, and contains what is inside it.**
    `length_cm`, `width_cm`, `height_cm` and `capacity_volume` are on
    `whs_warehouse_locations`, which is ONE table for the whole tree — so a floor, a
    lane and a rack are each measured exactly as a bay is. `capacity.gross_volume` is
    that cube: stated, else derived from the three sides, and **never derated** — the
    void factor answers "how much stock goes in here", containment answers "does this
    box enclose those boxes", and a rack derated to 80% still physically encloses all
    of its shelves.
    The rule: **a location is at least as big as the sum of the locations directly
    inside it**, enforced by `_assert_volume_contains` on every `create_bin` and
    `update_bin`, in both directions — shrinking a rack below its shelves is refused as
    well as growing a shelf beyond its rack. Checking each EDGE on each write is what
    makes it hold for N levels; a floor contains everything under it by induction, and
    no write re-reads the building to prove it. `>=`, not `>`: three 1 m3 shelves in a
    3 m3 rack is how racking is built. An **unmeasured** location claims nothing rather
    than zero, is counted separately, and is said out loud — a budget that silently
    treats four unmeasured shelves as taking no space is worse than one that admits it
    cannot answer. `GET /bins/{id}/volume-budget` serves that arithmetic to the form,
    so the sentence on screen and the rule the save enforces cannot drift apart.

### Stock with no location gets the warehouse's Unlocated location (2026-10-09)

A warehouse that keeps no locations banks GRN/QC stock at `bin_id = 0`. Switch it to
`is_bin_managed` and that stock stayed at bin 0 — counted in every total, joined to no
location, so no issue or movement picker could offer it (`bin_options` joins stock to
locations; the forms require a source location; floor scope filters on location ids).

`modules/warehouse/unlocated.py` gives it an address: ONE location per warehouse of
the storage-type kind **`UNLOCATED`** (pickable, top level, nothing may sit inside),
found by KIND never by code, and moves every bin-0 balance row into it through
`inventory.service.rehome_balance` — IN then OUT via `move_stock` (ledger ref type
`UNLOCATED`, at the row's own rate, the item's purchase price untouched), with the
reserved part carried by `allocation.lift_for_rehome` / `set_down_after_rehome`
(reservation rows and active project holds re-pointed, never released) and the
in-stock `whs_serial_numbers` re-addressed. Open documents are unaffected: a line
naming no location already means "wherever it is held".

It runs on the switch (`update_warehouse`), on the warehouse screen's press
(`POST /warehouses/{id}/unlocated/place`), from `scripts/place_unlocated_stock.py`
(`--apply`), and as a self-heal at the top of `bin_options` and
`issue_stock_sources` — because the shared masters API can flip the flag without the
warehouse module, and a return or transfer can still bank stock at bin 0. The heal is
one indexed EXISTS when there is nothing to do, runs in a SAVEPOINT and never fails a
read. `floor_scope_ids` adds each warehouse's Unlocated location, since it stands on
no floor. `unlocated.assert_location_write` refuses a second one, a child under it,
changing its kind, or switching it off while it holds stock. A bulk warehouse is
never touched: bin 0 is where its stock belongs.

### What a storage location IS, is a master (2026-09-05)

The kinds of storage location — floor, lane, rack, shelf, bin, cold room, refrigerator
— were an enum in three places at once: `shared.enums.BinType`, a `STORAGE_TYPES` tuple
the write schema validated against, and a `BIN_TYPES` array in `BinForm.tsx` with a
`defaultChildType` ladder beside it. They never fully agreed, and the live data has
always used **STAGING**, which the write schema rejected — so those locations could be
read and never saved from the form that owns them.

They are rows now. **Warehouse > Masters > Storage types** (was "Refrigeration types",
`/warehouse/masters/storage-types`), over `whs_warehouse_storage_types` and the new
`whs_storage_type_parents`. A cold room is a KIND OF LOCATION, not a separate idea,
which is what the old screen made it — there is no second "refrigeration type" to pick
on a bin any more, and `whs_warehouse_locations.storage_type_id` now means the kind.
`storage_type` still carries that row's code, denormalised, so every query already
reading the code keeps working; only `service._resolved_kind` writes the pair.

Four flags carry what used to be hardcoded about a kind, and all four fail SILENTLY if
they drift: `is_pickable` (the `BIN_TYPES` tuple, as data — what a bin picker offers),
`is_temperature_controlled` (was the browser asking whether the code contained "COLD"),
`allow_top_level`, and `sort_order` (the rung's depth, so every list reads floor, lane,
rack, shelf, bin rather than alphabetically).

**A kind sits where the master says it sits.** `whs_storage_type_parents` is which
kinds may hold which, and it is the SAME list on both sides: the location form offers
only locations of an allowed kind as a parent (`storageTypes.eligibleParents`), and
`storage_types.assert_can_sit_under` refuses the save. A screen that offers only racks
over a server that accepts anything is a screen nobody trusts twice. A kind with no
parents configured is NOT constrained — the list starts empty for a kind somebody has
just added, and refusing everything would make a new rung unusable on the day it exists.

`is_pickable` on a location row reads a per-process registry in
`shared/models/warehouse.py`, refreshed from the master by `storage_types.pickable_codes`
whenever the module reads or writes one. That is deliberate: it is a plain property on
an ORM row, so it cannot go to the database and a lazy relationship would raise
MissingGreenlet. Every QUERY that filters on pickability reads the master directly and
is therefore always right; the registry only decorates rows already loaded, and it
starts life holding the old tuple.

`StorageType` and `StorageTypeParent` are mapped in `shared/models/warehouse.py`, beside
`Bin` and for the same reason: the shared masters API (`/api/bins`,
`masters/defs.apply_bin`) has to check a location's kind, and shared may not import a
module (rule 5). The rules live in `modules/warehouse/storage_types.py`.

`c1a7d3f9b2e5` adds the columns and the table, seeds the standard ladder, seeds a kind
for every `storage_type` the DATA already uses that the ladder does not name, and
backfills `storage_type_id` from the code. It is **also the merge point** for the two
Alembic heads this tree had grown (`92c9c40ec9d7` and `fb6b1c0ef043`) — see the section
below for what two heads cost the last time. `bootstrap` seeds the ladder through
`provision_warehouse`, the test `engine` fixture through the same call, and
`POST /api/warehouse/storage-types/seed-defaults` puts it back on a site whose master
is empty. All three are idempotent and none of them corrects an edited row.

**The floor plan is a tree** (`/warehouse/masters/floor-plan`). It was a flat table,
which is what a list of `whs_warehouse_locations` looks like if you forget that
`parent_location_id` is the whole point — `F1-A1-R1-B2` sorted next to `F1-A1-R1-B1`
says nothing about which end of which floor either is on, and the codes are
near-identical by design. `list_locations` now serves `path`, `path_names`, `level`,
`parent_code`, `child_count`, `is_pickable` and the kind's `storage_type_name`, all
DERIVED on the way out: a stored path goes stale the day somebody re-parents a rack and
nothing tells you it has. It is still not a drawing — the table carries no surveyed
coordinates, and an invented layout would look authoritative while being fiction.

### A 500 on a screen that worked yesterday is usually an UNAPPLIED MIGRATION

Two outages on 2026-09-03, one cause: the database was behind the models.

`sys_audit_log` was missing `location`, `device_type`, `browser`, `os` and
`user_agent`. Every `write_audit` INSERT names all five, so **approving a material
request 500'd**, and so did the home dashboard. The migration that adds them
(`fb6b1c0ef043`) already existed, already idempotent — it had simply never been run,
because it sat on the second of two Alembic heads and `alembic upgrade head` refuses
to move with more than one.

So when a screen 500s, check drift BEFORE reading code:

```
.venv/Scripts/python -m alembic heads     # more than one? nothing is upgrading
.venv/Scripts/python -m alembic current
```

Compare the models to the live schema directly — SQLAlchemy's metadata against
`information_schema` — rather than guessing from the traceback. A missing COLUMN
raises 1054 the moment anybody opens that screen; a missing INDEX raises nothing at
all until a sort gets big enough or a JSON column widens the sort record (see the
section below).

As of 2026-09-09 the tree is back to **one head** (`f7a1c3e5d9b2`), so
`alembic upgrade head` moves again. Check `alembic heads` before assuming otherwise.
Three merge revisions now stand in that lineage, each of them schema-free and each
cut for the same reason — a branch and `qa` grew a migration apiece and neither side
would apply while there were two heads: `c1a7d3f9b2e5` joins `92c9c40ec9d7` and
`fb6b1c0ef043` (and adds the storage-type master), `b3e7c9a1d4f6` joins that to the
qa floor-access lineage, and `f7a1c3e5d9b2` joins THAT to `e4f5a6b7c8d9`, the indent
line-exclusion columns. A merge revision every time, never a re-pointed
`down_revision`: a database already stamped at one side would treat the other side's
revisions as ancestors it had passed and skip them in silence.

As of 2026-09-03 this database has **0 missing tables and 0 missing columns**, and 54
missing single-column indexes, all on `lgs_*` and `pro_*` tables that were created by
hand rather than by `create_all` (the bootstrap note explains why those exist). Those
are a performance matter, not a correctness one — but they are the reason a
`pro_*` list screen can be slow for no visible reason.

### Never sort a list on a non-indexed column of a JSON-bearing table (2026-09-03)

The stock ledger returned a 500 on every load. The cause was `ORDER BY created_at
DESC` over `SELECT *` on `stk_ledger`, which raised MySQL 1038, "Out of sort memory".

It is NOT a volume problem, and diagnosing it as one sends you looking in the wrong
place: the table held **333 rows**. `stk_ledger.serial_numbers` is a `json` column;
MySQL sizes a filesort record by each column's MAXIMUM possible width, a JSON
column's maximum is enormous, and one sort record alone therefore exceeds the default
`sort_buffer_size` of 256 KB. It fails identically at three rows and three million.

**Twenty-five tables here carry a JSON column** — `stk_ledger`, `stk_balance`, every
`hcm_*` mirror (`raw`), `wf_instances` (`resolved_chain`), `sys_audit_log`,
`sys_app_logs`, `inb_receipt_items`, the inspection items, `pro_po_revisions`. A list
query over any of them must order by an INDEXED column, and the primary key is
already indexed on every one.

Order by `id`, not by `created_at`, and it fixes a second defect at the same time:
`created_at` is not unique (a posting writes its whole batch in one transaction — 333
ledger rows share 168 distinct timestamps), so ordering on it leaves ties undefined
between one page and the next and rows repeat on page 2 or vanish. An auto-increment
primary key is the insert order AND unique, and reading it backwards is an index scan
with no sort at all.

Raising `sort_buffer_size` would also stop the error, and is the wrong fix: it hides a
full-table filesort behind a bigger buffer instead of removing it.

## Before finishing any task
Run `pytest` (must pass) and `npm run build` (must compile). Don't create files
outside the structure above.

---

## The HCM cutover (2026-08-10)

HCM was rebuilt and now serves `:8009` with a new key. Two things came with it: the
**sections** that say which distribution rung a post serves (`L I P`, `M.D.P` — the
only place the org states that a position is a stocking point), and a **populated
reporting tree**. The old `:8001` feed is still up and both payload shapes are still
read, so the base URL is the only switch.

What does NOT survive the switch is identity. HCM re-keyed everything except
employees: **0 of 3733 position ids and only 461 of 1504 office ids** carry over, and
8 employee ids came back holding a different person. So:

- Approval **ladders and any `POSITION`-pinned `wf_stages` row must be reconfigured**
  after a cutover; the rungs are role ids and those are new too (7 roles: SPH,
  Regional Manager, District Manager, OE, Driver, DEO, Store Keeper).
- `sys_local_credentials` is keyed on the employee id, and a sync never re-issues it.
  Where an id changed hands, that person's old password now opens a session as the
  new holder — `scripts/hcm_cutover.py` prints every one; re-issue them by hand.
- `hcm_position_assignments` is derived from the `assigned_employee` on each position,
  never from HCM's own `position-assignments` feed: the two id ranges overlap and
  would silently reseat people. That feed is out of `sync.NEEDED_ENTITIES` on purpose.

**Deploying it** is a `.env` change plus two commands, in this order, on whichever
database `DATABASE_URL` points at:

```
.venv/Scripts/python -m alembic upgrade head      # adds hcm_positions.section_id/
                                                  # section_name, hcm_offices.office_mode
.venv/Scripts/python -m scripts.hcm_cutover       # sync + retire the old generation
```

Both are idempotent — re-running the cutover retires 0 and reports 0 moves. Note that
pointing `DATABASE_URL` somewhere else does **not** carry data with it: each database
is brought up to date by running these two commands against it.

Stocking points are no longer a backfill: `inventory.locations.rebuild_stocking_points`
is registered in `hcm.sync.POST_SYNC_HOOKS`, so every sync derives the warehouses from
the sections and links the positions to them. On a database synced from empty that is
948 LIP + 33 MDP + 2 MAIN warehouses and 4004 `inv_position_locations` rows, built
without anyone asking for it.

---

## Deviations from the docs (and why)

The docs are Postgres + "HCM has no data yet"; reality differed. Precedence 03>02>01
was applied; these are the resolved conflicts:

- **DB is MySQL, not Postgres** (per request), and there is **no SQLite fallback** —
  the app and the tests both run on MySQL. No `JSONB`/`gin`/partial-unique-index/
  `ON CONFLICT`. Uses portable `JSON`, plain indexes, app-level "one active workflow
  per doc_type", row-lock numbering, ORM upserts. One Alembic migration
  (`alembic/versions/*_initial_schema.py`). Tests run against a `scm_erp_test`
  database (conftest derives it from `DATABASE_URL`, drop/create per test).
- **No `users` table** (doc 03). Identity = `hcm_employees`; JWT carries `employee_id`;
  `get_current_user` returns an employee.
- **Auth without an HCM login endpoint**: SCM verifies against local
  `sys_user_credentials` and issues its own JWT. Swap `auth.service.authenticate`
  for an HCM call later — token/`/me`/`require_permission` are unchanged.
- **Enums extended** beyond guide Part 6 (higher docs require them): `IndentStatus/
  POStatus.PENDING_APPROVAL`; `ApprovalAction.RETURNED/DELEGATED`; new
  `DocType, InstanceStatus, ApproverType, ApprovalMode, ConditionOperator/Logic, RefType`.
- **Positions are HCM-mirrored** (doc 03 §11): no local `positions` table; resolver
  reads `hcm_position_assignments`. HCM's positions carry `assigned_employee` inline
  (its own assignments feed is empty), so sync derives assignments from positions.
- **`seed.py` bootstraps mock `hcm_*` rows** (employees, positions, assignments,
  departments, facility) because HCM's facilities/assignments feeds are empty. Real
  HCM data arrives via `POST /api/hcm/sync/{entity}` (live at the configured
  `HCM_BASE_URL` with `X-API-Key`). Item search uses `LIKE` (no Postgres full-text).
- **e2e** includes the `send-to-vendor` step (the GRN guard requires
  `SENT_TO_VENDOR`), which the doc's short arrow-chain omitted.

- **Tests need a local MySQL.** The live `SCM` account cannot `CREATE DATABASE`, so
  the suite cannot build its `_test` schema on the shared server. Set
  `TEST_DATABASE_URL` in `backend/.env` to a MySQL you own; without it every
  DB-backed test silently skips. The suite drops and recreates ~85 tables per test,
  so a full run takes ~10 minutes.

Frontend built: shared client/auth/layout, `<Can>`, `<ResponsiveList>`, the indents
pages, admin/masters/rbac, and the inventory screens (stock balance, ledger, transfers,
fulfilment queue, material requests) on real endpoints. Procurement screens and the
warehouse module are still to come — the warehouse frontend currently in the repo was
built against a different backend contract and is to be rewritten (see
`docs/04_SCM_BUSINESS_FLOW.md`).

**Masters, after the 2026-07-28 overhaul** (`docs/superpowers/specs/2026-07-28-masters-overhaul-design.md`):

- Item codes are `L1L2L3-GEN-0001`. The serial is a locked `MAX+1` per
  category+general prefix, assigned once at create and **never** regenerated on an edit — stock,
  ledger rows and documents point at the code the item was created with. Brand and
  manufacturer are validated on the item but are not part of the code. Rows created
  before the change keep their longer `L1L2L3-GEN-BRAND-MFR-0001` shape, which is
  never rewritten.
- **One item row per code; brands are combinations of it (2026-10-23).** Creating an
  item whose general name already has a code adds the brand to THAT item
  (`crud.UseExistingRow`, answered with `merged_into_existing`) instead of a second
  row with the same code. Rows created the old way (one row per brand, same code) are
  merged by `scripts.consolidate_item_brands` (preview by default, `--apply` to save;
  run after `alembic upgrade head` + bootstrap, with a backup): the oldest active row
  survives, every sibling's lines/ledger/reservations/units move to it tagged with the
  sibling's brand (a sibling with no brand stays untagged), stock landing on one lot
  is summed, a clashing serial gets a suffix (`SN123-BETA` / `SN123-2`), and each code
  is saved ONLY if its stock, ledger, units, reservations and document row counts are
  identical before and after — otherwise that code is rolled back and reported. It
  also maps every item's old `brand_id` and tags the untagged stock of an item with
  exactly one brand. Until it runs, the mapping screen and the Brands tab already read
  every row of a code as one item.
- **Serials are demanded per LOT** (`warehouse.service._lot_has_units`): a lot with no
  recorded unit — stock from a sibling that was never tracked — is issued, moved and
  QC'd by quantity even when the item master says tracked. Bounded EXISTS, never a
  COUNT over `whs_serial_numbers`.
- Tax lives on `mst_hsn_codes` and is read at PO/GRN time, never copied onto an item.
  `mst_items.purchase_price` survives as the stock-valuation cost fallback, fed by
  GRN and hidden from the item form.
- A brand carries its manufacturers inline; there is no Brand-Manufacturer screen.
  A general name carries its brands the same way (`mst_brand_general_names`), so the
  item form narrows the whole chain: Category → General Name → Brand → Manufacturer.
  An **unmapped** general name falls back to every brand rather than to none — the
  mapping starts empty, and narrowing strictly would block every item create.
  Category names are unique **within a parent** (checked in Python — MySQL counts
  NULL `parent_id` values as distinct, so an index cannot do it).
- `mst_category_tags` is the one tagging surface for attributes, specs and features.
  `mst_attribute_mappings` is dead but not dropped; the migration copied it across.
- A package (`mst_packaging`) is a container type **and its own physical spec**: the
  outer box empty, the TARE weight, and the handling rules that follow from how it is
  built (stackable, max tiers, may it be turned, void factor). None of that depends on
  the contents, so it is configured once and inherited.
  How much of an item one holds lives on `mst_item_packaging`, one row per level, and
  the breakdown is multiplied up on read so totals cannot drift from their rungs. A
  rung is a full **packaging unit**: the conversion factor, an optional dimension
  OVERRIDE (blank means the container type's), the GROSS weight — item-specific, hence
  not on the container — and `is_default_putaway_unit`, at most one per item and
  enforced in `apply_item_packaging` for the reason `apply_vendor_item` gives about its
  preferred vendor. This is what `modules/warehouse/capacity.py` checks a bin against
  (rule 14); an item with no measured rung is one no location can report a fill for.
- Asset vs consumable is a per-item flag. The asset/consumable **code** is generated
  during putaway in the warehouse module, never in masters.
- Projects are read-only (HCM owns them): the write routes are not registered.
  Price lists left the API entirely; the tables remain, and are staying out.
- **Every master gets template/export/import for free** (`shared/masters/bulk.py`):
  `GET {base}/template`, `GET {base}/export`, `POST {base}/import`, all derived from
  the same Pydantic schema CRUD validates against. Import is **all-or-nothing** — every
  row is validated first and a single bad row rejects the file with the full problem
  list, because a half-applied master cannot be re-uploaded safely. An empty cell means
  "say nothing about this column" (the schema default applies), never `None`.
- `GET {base}/{id}/usage` counts what points at a row before it is deactivated.
  Declared in `MasterDef.usage` as `(label, table, column)` strings, not models —
  most referents live in `app.modules` and shared may not import a module (rule 5).
- `mst_vendor_items` (vendor rate, lead time, MOQ, preferred supplier) is a master
  with a screen. At most one preferred vendor per item, enforced in `apply_vendor_item`
  — "at most one TRUE per item" is not something a unique index can express.
- **69 of 90 live items predate the mandatory general-name/brand/manufacturer rule**
  and hold NULLs, so exporting the item master and re-importing it rejects those rows
  with "Field required". That is the data being incomplete, not the importer.
