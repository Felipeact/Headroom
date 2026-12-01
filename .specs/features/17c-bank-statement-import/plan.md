# 17c - Import bank and card statements (PDF)

Status: draft for review. No code is written yet. Plaid stays the primary bank source (specs 12-17); this path sits beside it and is not a second Plaid item.

## Problem

Plaid does not reliably connect RBC personal accounts (reported breakage since September 2025). Owners of personal accounts need another way to get their chequing, Visa and Mastercard activity into Headroom so the 13-week forecast has data. The only source every owner can get is the PDF statement their bank already produces.

When this ships, an owner uploads one or more PDF statements for a chequing account or a credit card. Headroom reads the text, checks that the statement's own totals reconcile, shows the owner the parsed transactions, and saves them only after the owner confirms. Nothing is saved from a statement that fails the checks.

## Scope

In: text-based PDFs from RBC (chequing, RBC Rewards+ Visa; Mastercard once a sample is supplied). Personal accounts (open question 1).

Out: scanned PDFs (no OCR; rejected with a message), other banks, automatic statement retrieval, any bank login, CSV/QFX (a later spec, same pipeline), editing parsed rows after save (the owner deletes the import and re-uploads).

## Flow

1. Owner opens "Import statements" (web, new page, placement) -> uploads a PDF, max 10 MB, `application/pdf` only, up to 12 files per session.
2. API `POST /v1/businesses/{business_id}/statement-imports` (multipart) -> `require_member(Role.OWNER)` (AD-031) -> `bank_import.service.parse_statement`.
3. Parser: `pdftotext`-equivalent text extraction (library chosen in open question 3), then the parser for the detected statement type. Type is detected from fixed header text, never from the file name.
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
| transfers | a chequing payment to a card is an internal transfer, not spending (default, open question 4). Card payments received are the matching credit |
| forecasting | forecasting reads transactions through events only; a `statements.imported` handler (AD-055) feeds the existing transaction read path. No `bank_transactions` writes from `bank_import` |
| storage | PDFs are not stored; the uploaded bytes live only in memory during parsing. Only parsed rows, masked account (last four), period and totals are stored |
| API | 4 routes; `contracts/openapi.json` and `schema.d.ts` regenerated (AD-015, AD-016) |
| dependencies | one PDF text library in `services/core` (open question 3), added with `uv add` |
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

## Open questions (must be answered before checks are written)

1. **Personal accounts.** Headroom's tenancy is `business_id` everywhere, and AGENTS.md describes businesses only. Should a personal user get a personal "business" record (one owner, one included account), or should this module take a separate `person_id` tenancy? The second is a larger change touching spec 11.
2. **Visa reconciliation.** The statement shows previous balance, purchases, payments and new balance, plus an installment-plan section. The exact identities that must hold are not yet confirmed from the sample; the parser checks only totals it can read directly.
3. **PDF text library.** Candidates: `pypdf` (pure Python, text may need layout recovery) or `pdfplumber` (keeps positions, which helps the column split on the chequing table). Choose after reading both docs (AGENTS.md "Read the docs first"); a test fixture will decide between them.
4. **Card payments from chequing.** Default in this plan: the chequing payment is a transfer and the card purchases are spending. Confirm this is what the owner expects.
5. **Mastercard sample.** Needed before the Mastercard parser's checks can be written. Synthetic only (AGENTS.md).
6. **Who may upload.** Owners only (like Plaid, spec 12), or bookkeepers too (spec 31)?

## Checks plan (to be written after the open questions close)

Slices: S1 import one chequing statement from a synthetic PDF and reconcile it; S2 Visa; S3 refuse mismatched, scanned and foreign PDFs; S4 confirm, delete, dedupe and expiry; S5 the web page (loading, empty, error, 375 px, keyboard, axe). Every route gets a cross-business `404` test (AGENTS.md "Security"). Synthetic PDFs are generated in `services/core/tests/fixtures/statements/` from text templates; no real statement is committed.
