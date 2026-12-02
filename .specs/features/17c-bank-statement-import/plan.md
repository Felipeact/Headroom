# 17c - Import bank and card statements (PDF)

Status: decisions closed 2026-12-01; checks and build next. No code is written yet. Plaid stays the primary bank source (specs 12-17); this path sits beside it and is not a second Plaid item.

## Problem

Plaid does not reliably connect RBC personal accounts (reported breakage since September 2025). Owners of personal accounts need another way to get their chequing, Visa and Mastercard activity into Headroom so the 13-week forecast has data. The only source every owner can get is the PDF statement their bank already produces.

When this ships, an owner uploads one or more PDF statements for a chequing account or a credit card. Headroom reads the text, checks that the statement's own totals reconcile, shows the owner the parsed transactions, and saves them only after the owner confirms. Nothing is saved from a statement that fails the checks.

## Scope

In: text-based PDFs from RBC (chequing, RBC Rewards+ Visa, Mastercard).

Out: scanned PDFs (no OCR; rejected with a message), other banks, automatic statement retrieval, any bank login, CSV/QFX (a later spec, same pipeline), editing parsed rows after save (the owner deletes the import and re-uploads). In: personal and business accounts (decision 1); owners and bookkeepers with access (decision 6).

## Flow

1. Owner opens "Import statements" (web, new page, placement) -> uploads a PDF, max 10 MB, `application/pdf` only, up to 12 files per session.
2. API `POST /v1/businesses/{business_id}/statement-imports` (multipart) -> `require_member(Role.OWNER)` (AD-031) -> `bank_import.service.parse_statement`.
3. Parser: `pdftotext`-equivalent text extraction (`pdfplumber`, decision 3), then the parser for the detected statement type. Type is detected from fixed header text, never from the file name.
4. Reconciliation: opening balance + deposits - withdrawals = closing balance (chequing); previous balance + purchases - payments/credits = new balance (card). Any mismatch -> `422`, nothing stored.
5. Result is a draft import (table `statement_imports`, status `draft`) holding the parsed rows (table `statement_transactions`). `201` with the draft and its rows, masked account, period, totals.
6. Owner reviews the rows on the page and presses "Save". `POST .../statement-imports/{id}/confirm` -> status `saved`, publishes `statements.imported` (AD-047).
7. Pending drafts expire after 24 hours; a cron-free check in the nightly job (AD-056) deletes them.
8. Duplicates: a statement whose type, masked account and period match a saved import is refused with `409` (owner can delete the old import first).

## Impact

| Front | What changes |
| --- | --- |
| domain | new term: `StatementImport` - one uploaded PDF, one account, one period, reconciled. New term: `StatementTransaction` - one parsed line. Both owned by `bank_import` |
| cash rules | imported chequing rows count as cash only when the account is included (AD-040 rules apply to a new `bank_import` account record). Card rows are never cash (AGENTS.md "What counts as cash") |
| transfers | a chequing payment to a card is an internal transfer, not spending (decision 4). Card payments received are the matching credit |
| forecasting | forecasting reads transactions through events only; a `statements.imported` handler (AD-055) feeds the existing transaction read path. No `bank_transactions` writes from `bank_import` |
| storage | PDFs are not stored; the uploaded bytes live only in memory during parsing. Only parsed rows, masked account (last four), period and totals are stored |
| API | 5 routes; `contracts/openapi.json` and `schema.d.ts` regenerated (AD-015, AD-016) |
| dependencies | `pdfplumber` in `services/core`, added with `uv add pdfplumber` (decision 3) |
| copy | new `Import.Statements` namespace in `messages/en.json` |
| migrations | two new tables, `statement_imports` and `statement_transactions`, one migration chained from head `d9c9a5be98fb` |

## Relations

```mermaid
erDiagram
    businesses ||--o{ statement_imports : "business_id - uuid, no FK, tenancy filter"
    statement_imports ||--|{ statement_transactions : "import_id - FK statement_imports.id"
```

Both tables are owned by `bank_import` and read by nothing else. Rows are never shared with `bank_sync`'s tables.

## Surface

| Route | In | Out | Status |
| --- | --- | --- | --- |
| `POST /v1/businesses/{business_id}/statement-imports` | path `business_id`; multipart `file` (PDF) | draft `id`, `statement_type`, `account_mask`, `period_start`, `period_end`, `totals`, `transactions[]` | `201`, `401`, `403`, `404`, `409`, `413`, `415`, `422` |
| `GET /v1/businesses/{business_id}/statement-imports` | path `business_id` | `{"items": [...]}` newest first, no rows | `200`, `401`, `403`, `404` |
| `GET /v1/businesses/{business_id}/statement-imports/{import_id}` | path ids | one import with its `transactions[]` (added so the review page can reload a draft) | `200`, `401`, `403`, `404` |
| `POST /v1/businesses/{business_id}/statement-imports/{import_id}/confirm` | path ids | the saved import | `200`, `401`, `403`, `404`, `409` |
| `DELETE /v1/businesses/{business_id}/statement-imports/{import_id}` | path ids | none | `204`, `401`, `403`, `404` |

## Landing

| One-way door | Literal shape | Alternative rejected |
| --- | --- | --- |
| 1. Own module and tables | `app/modules/bank_import/` (AD-023 layout); tables `statement_imports`, `statement_transactions`, each with `business_id uuid` (no FK) and the `statement_imports.id` FK on the child; `migrations/env.py` imports `bank_import.models` | reusing `bank_transactions` would break "each module owns its tables" (AGENTS.md) and tangle Plaid's cursor logic |
| 2. Parsers are plain functions | `bank_import/parsers/<issuer>_<kind>.py`, each `parse(text: str) -> ParsedStatement` with no I/O; detection by header strings in a registry | a class hierarchy adds no value for three fixed layouts |
| 3. Masked account only | `account_mask` = last four digits; full numbers are never stored, logged or returned (AGENTS.md) | storing the full number would break the security rules |
| 4. Transfers and cash rules | a chequing payment to a card is a transfer; card rows are `is_cash = false`; chequing rows are cash only when the import's account is marked included | counting card payments as spending double-counts every card purchase |
| 5. Event-only handoff | `statements.imported` (`noun.past_tense_verb`, AD-047) with `business_id`, `import_id`, `added` (int); forecasting subscribes via `SUBSCRIPTIONS` (AD-055) | direct calls into forecasting would break module independence |
| 6. Reconcile or refuse | a statement with no reconciling totals is `422` with the detected type and which total failed; no partial import | saving rows that do not add up would put wrong numbers into the forecast |
| 7. Text-only PDFs | scanned PDFs (no text layer) are `422` with "This PDF has no text. Upload a statement downloaded from online banking." | OCR adds a dependency and error mode for little gain on bank PDFs |

## Decisions (closed 2026-12-01)

1. **Tenancy: personal and business.** Registration asks whether the account is personal or business. The business record gets `kind` (`personal` | `business`); `business_id` stays the tenancy key everywhere, so spec 11 changes by one column and one question, not a new model.
2. **Visa reconciliation.** Verified on the sample (all totals read from the statement, none assumed):
   - (a) previous account balance + sum of transaction rows (payments negative) = total account balance;
   - (b) total account balance - installments not yet due = new balance.
   The sample passes both: 14,587.20 - 2,227.00 + 3,324.98 = 15,685.18, and 15,685.18 - 7,029.68 = 8,655.50. Purchase rows include interest lines (`PURCHASE INTEREST`, `INSTALLMENT INTEREST`), so the summary's "Purchases & debits" (3,137.86) plus "Interest" (187.12) equals the row sum. The check counts interest and fee rows as purchases.
3. **PDF library: `pdfplumber`.** Compared on the sample: `pypdf` extracts text but loses column position, and the Visa summary sits on the same lines as transactions, so it cannot tell them apart. `pdfplumber` returns word coordinates, so amounts are separated by column (transaction column x1 < 420 on the sample). To add with `uv add pdfplumber` in `services/core`; the version is pinned by the lockfile.
4. **Card payments.** Confirmed: a chequing payment to a card is an internal transfer; card purchases are spending.
5. **Mastercard.** Also a PDF; it uses the Visa parser's layout family. Its checks are written from a synthetic copy and verified against a real sample before it ships.
6. **Who can upload.** Owners and bookkeepers with access (spec 31).

## Checks plan (next step)

Slices: S1 import one chequing statement from a synthetic PDF and reconcile it; S2 Visa; S3 refuse mismatched, scanned and foreign PDFs; S4 confirm, delete, dedupe and expiry; S5 the web page (loading, empty, error, 375 px, keyboard, axe). Every route gets a cross-business `404` test (AGENTS.md "Security"). Synthetic PDFs are generated in `services/core/tests/fixtures/statements/` from text templates; no real statement is committed.

## Proposal: how saved statements reach the forecast (needs approval before any code)

Status: **Option A approved 2026-12-02 and built.** The stale-balance question was not answered, so the default was used: the connection counts as synced as of the newest statement's last day, and the existing 48-hour staleness rule marks the forecast incomplete once that is old. Changing it to ask for today's balance is a later change. A statement that overlaps a saved one of the same account is refused (409), so no day is counted twice.

**The problem.** Forecasting, alerts and the dashboard read accounts, balances and transactions only through `bank_sync` (`list_connections`, `all_transactions`). A saved statement import lives in `bank_import`'s own tables, so today it changes nothing in the forecast. Cash rules (only included checking and savings count) and transfer labelling (a chequing payment to a card is not spending) already live in `bank_sync`.

**Option A (recommended): `bank_sync` materialises saved statements.** `bank_sync` subscribes to `statements.imported` and reads the import through `bank_import.service` (allowed: `service.py` and `events.py` only). For each statement account it keeps one connection with `source = 'statement'` and one account (checking or credit card, last four digits), whose balance is the newest saved statement's closing balance and whose transactions are the saved rows (IDs `statement-<import_id>-<position>`). Forecasting, alerts, the dashboard and the existing transfer and card-payment labelling (spec 16) then work unchanged.
- Changes in `bank_sync`: a `source` column (migration, `plaid` default, check constraint); the nightly job, Plaid webhooks, repair and login-required handling skip `statement` connections; Settings > Banks lists them with "Delete statement" in place of "Disconnect".
- Cost: touches Done specs 12-17 and the production Plaid paths, so it needs its own checks and a careful migration. The earlier Flinks and Yodlee work was removed for the same reason (a second source threaded through `bank_sync`), so this is the part to be sure about.

**Option B: forecasting reads a second source through a port.** Cleaner boundaries, much larger change (every `bank_sync_service` call in forecasting, alerts and the dashboard).

**Option C: stop at storage.** Imports are reviewed and saved but do not feed the forecast yet; useful as a ledger only.

**A caveat that applies to every option.** A statement's closing balance is as of its end date, which can be weeks old. A 13-week forecast starting from it would be anchored in the past. Choices: show an "as of" date and a warning beside the forecast when the newest statement is more than N days old; or ask for today's balance at the end of the review step. Needs a decision.

**Questions**
1. Option A, B or C?
2. For the stale-balance caveat: warn when the newest statement is more than 14 days old, or ask for today's balance?
3. Should a statement account that comes from a Visa count as a card (liability, never cash), matching the rule in AGENTS.md? (Assumed yes.)
