# 17c - Import bank and card statements (PDF) checks

Profile: standard
Plan: `.specs/features/17c-bank-statement-import/plan.md`

13 slices · 59 checks · 7 one-way doors (plan, Landing) · 0 open questions (decisions closed 2026-12-01; Mastercard checks in S9 wait for a sample)

Fixtures: every PDF used by a check is generated from text templates in `services/core/tests/fixtures/statements/` with invented names, invented account numbers (`XXXX` masks only) and invented amounts that reproduce the same identities as the real layouts. No real statement is committed, read in a test, or printed in a log. Commands run from `services/core/` (`uv run pytest ...`) or `frontend/` (`npx vitest run ...`, `npx playwright test ...`).

Two checks are exact by construction: the synthetic fixtures must satisfy the same identities checked in S3 and S4, or the fixture is wrong, not the parser.

## Checks

### S1 - Fixtures and type detection · 4 files · ~20k

**C1** - `tests/fixtures/statements/build.py` generates `chequing_cad.pdf`, `visa_cad.pdf`, `mastercard_cad.pdf` (text-only PDFs, no images) deterministically: running it twice gives byte-identical files.
Proof: `uv run pytest tests/test_statement_fixtures.py -k "deterministic"`

**C2** - Every generated PDF's extracted text contains no run of 13 or more digits, and its descriptions are plainly invented. (Changed from the first draft: a list of the real names and numbers to forbid would itself put them in the repo, so the check uses the fixtures' own vocabulary instead.)
Proof: `uv run pytest tests/test_statement_fixtures.py -k "no_card_numbers"`

**C3** - `detect_statement_type(text)` returns `chequing_rbc` for the chequing fixture, `visa_rbc` for the Visa fixture, `mastercard_rbc` for the Mastercard fixture once S9 lands, and `None` for a generic text file with no statement headers.
Proof: `uv run pytest tests/test_statement_detect.py -k "detects_known_types"`

**C4** - Detection ignores the file name: the chequing fixture saved as `visa.pdf` is still detected as `chequing_rbc`.
Proof: `uv run pytest tests/test_statement_detect.py -k "ignores_file_name"`

### S2 - Chequing parser · 5 files · ~40k

**C5** - `parse_chequing(pages)` reads the opening balance, total deposits, total withdrawals and closing balance from the summary block, as integer cents with the sign rule (withdrawals negative).
Proof: `uv run pytest tests/test_parse_chequing.py -k "summary_totals"`

**C6** - Each transaction row yields a date (year from the statement period, month/day from the row), a description, and one amount, negative when read from the Withdrawals column and positive when read from the Deposits column, decided by x-position against the header, never by text.
Proof: `uv run pytest tests/test_parse_chequing.py -k "column_sign"`

**C7** - A withdrawal and a deposit in the same row position on two pages (column offsets differ between pages, as in the sample) are still assigned to the right column.
Proof: `uv run pytest tests/test_parse_chequing.py -k "column_offsets_per_page"`

**C8** - Sum of parsed rows equals (total deposits - total withdrawals) exactly; the closing balance equals opening + that sum; both in cents.
Proof: `uv run pytest tests/test_parse_chequing.py -k "reconciles"`

**C9** - A running `Balance` column that disagrees with the row arithmetic by one cent anywhere makes the parse fail with `ReconciliationError` naming the row's index (not its text).
Proof: `uv run pytest tests/test_parse_chequing.py -k "running_balance_mismatch"`

### S3 - Visa parser · 4 files · ~30k

**C10** - `parse_visa(pages)` reads previous account balance, payments & credits, purchases & debits, cash advances, interest, fees, total account balance, installments not yet due and new balance, as integer cents; payments and credits are negative.
Proof: `uv run pytest tests/test_parse_visa.py -k "summary_totals"`

**C11** - Each transaction row uses its transaction date (first date on the row), the posting date is ignored for ordering but stored as `posted_on`, and the amount is taken only from the transaction column (x1 less than the summary column's start), never from the summary block on the same line.
Proof: `uv run pytest tests/test_parse_visa.py -k "transaction_column_only"`

**C12** - Identity (a) holds: previous account balance + sum of transaction rows = total account balance, both in cents. A fixture where one row is dropped fails with `ReconciliationError` naming identity (a).
Proof: `uv run pytest tests/test_parse_visa.py -k "identity_a"`

**C13** - Identity (b) holds: total account balance - installments not yet due = new balance. A fixture with a wrong installment total fails with `ReconciliationError` naming identity (b).
Proof: `uv run pytest tests/test_parse_visa.py -k "identity_b"`

### S4 - Refusals · 4 files · ~25k

**C14** - A PDF with no text layer (a blank page with an embedded image) returns `422` with detail exactly `"This PDF has no text. Upload a statement downloaded from online banking."`, and the parser is never called past extraction.
Proof: `uv run pytest tests/test_statement_refusals.py -k "scanned_pdf"`

**C15** - A file whose first bytes are not `%PDF-` returns `415` with detail `"Upload a PDF statement."`, even if the client sent `application/pdf` as the content type.
Proof: `uv run pytest tests/test_statement_refusals.py -k "not_a_pdf"`

**C16** - A PDF larger than 10 MB returns `413` with detail `"That file is larger than 10 MB."`; the bytes are not read past the limit.
Proof: `uv run pytest tests/test_statement_refusals.py -k "too_large"`

**C17** - A valid text PDF that matches no known type returns `422` with detail `"We don't recognise this statement yet. Upload a RBC chequing or Visa statement."` and nothing is saved (no `statement_imports` row).
Proof: `uv run pytest tests/test_statement_refusals.py -k "unknown_type"`

### S5 - Upload API and tenancy · 6 files · ~45k

**C18** - As the owner, `POST /v1/businesses/{business_id}/statement-imports` with the chequing fixture returns `201` with keys exactly `id`, `statement_type`, `account_mask`, `period_start`, `period_end`, `totals`, `transactions`; `account_mask` is the last four digits of the fixture account only.
Proof: `uv run pytest tests/test_statement_api.py -k "upload_returns_draft"`

**C19** - A bookkeeper with access (spec 31 role) gets `201`; a member of another business gets `404` `"Business not found."` (AD-031), and no row is created for either request.
Proof: `uv run pytest tests/test_statement_api.py -k "tenancy_upload"`

**C20** - A GET of another business's import by id returns `404`; the list endpoint returns only the caller's business rows (seeded from two businesses, the assertion is on exact ids).
Proof: `uv run pytest tests/test_statement_api.py -k "tenancy_read"`

**C21** - Uploading the same statement type, masked account and period a second time while the first is `saved` returns `409` with detail `"This statement overlaps one you already imported. Delete the earlier import to replace it."`.
Proof: `uv run pytest tests/test_statement_api.py -k "duplicate_saved"`

**C22** - A registration question (spec 10/11 change): `POST /v1/businesses` accepts `kind` `personal` or `business` (an omitted value means `business`, so existing clients keep working; any other value is `422`), stores it, and never changes it; every business JSON returns `kind` (AD-032 gains the field), and onboarding step 2 asks it as a two-choice radio group.
Proof: `uv run pytest tests/test_businesses.py -k "personal or kind"` and `npx vitest run tests/business-form.test.tsx -t "kind|personal"`

### S6 - Draft, confirm, delete, expiry · 5 files · ~35k

**C23** - The draft's `transactions` rows are not counted as cash or forecast input until confirmed: after upload and before confirm, `GET` of the forecasting input path (through its service) returns no rows from this import.
Proof: `uv run pytest tests/test_statement_confirm.py -k "draft_not_used"`

**C24** - `POST .../confirm` on a draft returns `200`, sets status `saved`, writes its rows once, and publishes `statements.imported` once with `business_id`, `import_id`, `added` equal to the row count.
Proof: `uv run pytest tests/test_statement_confirm.py -k "confirm_publishes_once"`

**C25** - Confirming twice returns `200` the second time with the same body and writes nothing new (idempotent, AGENTS.md "Idempotency").
Proof: `uv run pytest tests/test_statement_confirm.py -k "confirm_twice"`

**C26** - `DELETE` of a saved import removes the import and its rows in one transaction, publishes `statements.imported` with `removed` equal to the row count, and returns `204`.
Proof: `uv run pytest tests/test_statement_confirm.py -k "delete_removes_rows"`

**C27** - A draft older than 24 hours is deleted by the nightly job (AD-056 `jobs` entry), and running the job twice deletes nothing the second time.
Proof: `uv run pytest tests/test_statement_drafts_job.py`

### S7 - Events, cash and labels · 4 files · ~30k

**C28** - (Changed after the Judge review, F3.) A statement with no lines is still announced when it is saved or deleted, with a count of 0: its balance still counts as cash, so the accounts must be rebuilt.
Proof: `uv run pytest tests/test_statement_api.py -k "empty_statement_is_still_announced"`

**C29** - A chequing import whose account is included (AD-040) adds its rows to cash; the same import with the account excluded adds nothing to cash.
Proof: `uv run pytest tests/test_statement_events.py -k "included_only"`

**C30** - Visa rows never count as cash, even with the card marked included; the `ck` rule (AD-040 `ck_bank_accounts_included_cash`) is the only path, enforced in the database as well.
Proof: `uv run pytest tests/test_statement_events.py -k "card_never_cash"`

**C31** - A chequing row whose description matches a Visa payment (the card's "PAYMENT - THANK YOU" line on the same day and amount, within one day) is labelled `internal_transfer`; the matching card credit is labelled the same; purchases are labelled `card_purchase` (AD-057 values).
Proof: `uv run pytest tests/test_statement_labels.py -k "card_payment_transfer"`

### S8 - Security and data handling · 5 files · ~30k

**C32** - The stored `statement_imports` row holds `account_mask` (4 characters) and no column holds the full account or card number (checked by a schema test over the model's columns).
Proof: `uv run pytest tests/test_statement_security.py -k "no_full_number_column"`

**C33** - No PDF bytes are written to disk or to the database during the request: the test patches `open`/`write` and the storage layer and asserts neither is called with the file body.
Proof: `uv run pytest tests/test_statement_security.py -k "bytes_not_stored"`

**C34** - Logs and the audit record for an upload contain none of: the full number, the cardholder or account holder name, any transaction description; the test captures structlog output and checks against the fixture's invented names and descriptions.
Proof: `uv run pytest tests/test_statement_security.py -k "logs_clean"`

**C35** - Every route in S5 and S6 has a cross-business test (C19, C20 and the confirm/delete equivalents); a route without one fails `tests/test_tenancy_coverage.py`.
Proof: `uv run pytest tests/test_tenancy_coverage.py`

**C36** - An unauthenticated `POST` to the upload route returns `401` with `WWW-Authenticate: Bearer` and the AD-021 detail, and the body is not read.
Proof: `uv run pytest tests/test_statement_security.py -k "unauthenticated"`

### S9 - Mastercard parser · 2 files · ~15k (blocked on the Mastercard sample)

**C37** - `parse_mastercard` passes C10-C13 on a synthetic Mastercard fixture built from the real Mastercard sample's layout (not yet supplied). Blocked until the owner sends a synthetic or redacted sample.
Proof: `uv run pytest tests/test_parse_mastercard.py`

**C38** - Mastercard's identities are written from the real statement's summary block once supplied; until then the check is marked `xfail` with the reason "no Mastercard sample yet" and counted as open in `verification.md`.
Proof: `uv run pytest tests/test_parse_mastercard.py -k "identities"`

### S10 - Web page · 7 files · ~50k

**C39** - `/statements` (new page under the app shell, with a `Statements` nav link) and `/statements/{importId}` for the review calls `auth.protect()` (AD-026) and lists the business's imports from `GET .../statement-imports` through the typed client (AD-017); a `401` from the API redirects to sign-in.
Proof: `npx vitest run tests/statements-page.test.tsx -t "lists each statement"`

**C40** - Loading, empty and error states exist: a skeleton while loading, the text `"No statements yet. Upload a PDF to start."` when empty, and `"We couldn't load your statements. Try again."` with a retry on error (all strings from `messages/en.json`).
Proof: `npx vitest run tests/statements-page.test.tsx -t "empty state|error state|loading state"`

**C41** - Upload form: a file input accepting only `application/pdf`, an in-page message for a `413` or `422`, and a disabled "Parse" button until a file is chosen; touch target at least 44 px (AGENTS.md).
Proof: `npx vitest run tests/statements-page.test.tsx -t "upload form"`

**C42** - The review step shows parsed rows, totals, masked account and period; "Save" calls confirm; "Delete" asks for confirmation before calling delete. No money is formatted outside `lib/format.ts`.
Proof: `npx vitest run tests/statements-page.test.tsx -t "statement review"` (the end-to-end save needs a synthetic statement PDF, open with C1)

**C43** - At 375 px wide there is no horizontal page scroll on the list, upload and review states (Playwright `scrollWidth <= clientWidth`).
Proof: `npx playwright test e2e/statements.spec.ts -g "375 pixels"` (needs Clerk dev keys and the API; not run in the build environment)

**C44** - The whole flow (choose file, parse, review, save, delete) works with the keyboard alone, with visible focus; the Playwright test uses only `Tab`, `Enter` and `Space`.
Proof: `npx playwright test e2e/statements.spec.ts -g "keyboard only"` (same needs)

**C45** - The page passes an axe check in each state (empty, list, review, error) with no violations.
Proof: `npx playwright test e2e/statements.spec.ts -g "passes axe"` (same needs)

### S11 - Contracts · 2 files · ~10k

**C46** - `contracts/openapi.json` and `frontend/lib/api/schema.d.ts` are regenerated and match the export (`uv run python -m app.export_openapi` then `npm run api:types`, with `git diff --exit-code` clean) (AD-015, AD-016, AD-018).
Proof: `uv run python -m app.export_openapi && git diff --exit-code -- ../../contracts/openapi.json`

### S12 - Saved statements reach the forecast (option A) · tests in `test_statement_accounts.py`, `test_statement_forecast.py`

**C47** - Saving a chequing statement creates one `statement` connection with an included checking account holding the closing balance, the statement's lines as transactions (our sign, statement dates), `last_synced_at` at the end of the period, and publishes `transactions.synced` once.
Proof: `uv run pytest tests/test_statement_accounts.py -k "creates_an_included_cash_account"`

**C48** - A saved Visa statement becomes a credit card account that is never included in cash.
Proof: `uv run pytest tests/test_statement_accounts.py -k "card_statement_is_a_card"`

**C49** - A chequing payment to the card and the card's matching payment are both labelled `card_payment` and linked; card purchases are `card_purchase`.
Proof: `uv run pytest tests/test_statement_accounts.py -k "payment_to_the_card"`

**C50** - Rebuilding twice changes nothing and publishes nothing; deleting statements removes their accounts, lines and, when none remain, the connection.
Proof: `uv run pytest tests/test_statement_accounts.py -k "saving_again or deleting"`

**C51** - A statement connection cannot be repaired, disconnected or given a link token (404), and the nightly job never picks it up.
Proof: `uv run pytest tests/test_statement_accounts.py -k "cannot_be_repaired or never_picks_up"`

**C52** - A business with only saved statements gets a 13-week forecast whose opening balance is the closing balance; the dashboard's cash on hand excludes the card.
Proof: `uv run pytest tests/test_statement_forecast.py`

**C53** - A statement overlapping a saved one of the same account is refused with 409; the next period is accepted.
Proof: `uv run pytest tests/test_statement_api.py -k "overlapping_period"`

**C54** - Settings > Bank connections shows a statement account's as-of date and a "Manage statements" link, with no Disconnect or Reconnect.
Proof: `npx vitest run tests/bank-settings-page.test.tsx -t "statement accounts"`

### S13 - Judge review fixes (F1-F4, F6)

**C55** - A PDF with more than 40 pages is refused (422, "This PDF has too many pages for one statement. Upload a single statement.") before any page is read; the worst 10 MB case went from 90 s to under 1 s.
Proof: `uv run pytest tests/test_statement_intake.py -k "too_many_pages"`

**C56** - Two rebuilds of one business at the same moment both finish and leave one connection (per-business advisory lock); without the lock one fails.
Proof: `uv run pytest tests/test_statement_accounts.py -k "two_rebuilds_at_once"`

**C57** - A saved statement with no lines still becomes an account holding its balance, and deleting it removes the account.
Proof: `uv run pytest tests/test_statement_accounts.py -k "no_lines_still_becomes"`

**C58** - The hourly `statement_accounts` job rebuilds statement accounts a failed handler missed, removes accounts whose statements are gone, changes nothing on a second run, and one failing business does not stop the others.
Proof: `uv run pytest tests/test_statement_accounts_job.py`

**C59** - (Judge F5.) A statement chequing account starts excluded from cash when the business already counts a Plaid-connected account, so a connected account and its own statement do not double the cash; the owner can switch it on in Settings.
Proof: `uv run pytest tests/test_statement_accounts.py -k "not_cash_when_a_plaid_account"`

## Doors touched

| Door | Checks |
| --- | --- |
| 1 Own module and tables | C18-C27, C32 |
| 2 Parsers are plain functions | C3-C13 |
| 3 Masked account only | C2, C32, C34 |
| 4 Transfers and cash rules | C23, C29-C31 |
| 5 Event-only handoff | C24-C26, C28 |
| 6 Reconcile or refuse | C8-C9, C12-C14, C17 |
| 7 Text-only PDFs | C14 |

## Open at close

- C37 and C38 wait on the Mastercard sample; they are marked open, not passing.
- The registration `kind` field (C22) is built (migration `d14b3d80489e`); it still needs the Railway staging deploy to run that migration, and the Playwright onboarding spec to be run with real Clerk keys.
