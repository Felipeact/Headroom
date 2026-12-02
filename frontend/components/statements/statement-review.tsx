"use client"

import { ArrowLeft } from "lucide-react"
import Link from "next/link"
import { useRouter } from "next/navigation"
import { useState, useTransition } from "react"
import { useTranslations } from "next-intl"
import { toast } from "sonner"
import { confirmStatement } from "@/app/(app)/statements/actions"
import { DeleteStatementDialog } from "@/components/statements/delete-statement-dialog"
import { TransactionTable } from "@/components/statements/transaction-table"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { Toaster } from "@/components/ui/sonner"
import type { StatementImportDetail } from "@/lib/api/statements"
import { formatDate, formatExactMoney } from "@/lib/format"

// The statement's own totals, in the order they are printed; only keys the statement has show.
const TOTAL_ORDER = [
  "opening_cents",
  "deposits_cents",
  "withdrawals_cents",
  "closing_cents",
  "previous_cents",
  "payments_credits_cents",
  "purchases_debits_cents",
  "cash_advances_cents",
  "interest_cents",
  "fees_cents",
  "total_cents",
  "installments_cents",
  "new_balance_cents",
] as const

// Review one imported statement (spec 17c): what was read, the totals it reconciled against, and
// Save (so the transactions count) or Delete.
export function StatementReview({ businessId, statement }: { businessId: string; statement: StatementImportDetail }) {
  const t = useTranslations("Statements")
  const router = useRouter()
  const [error, setError] = useState<string | null>(null)
  const [pending, startSave] = useTransition()
  const saved = statement.status === "saved"
  const name = `${t(`types.${statement.statement_type}`)}, ${t("accountEnding", { mask: statement.account_mask })}`
  const totals = TOTAL_ORDER.filter((key) => key in statement.totals)

  function save() {
    setError(null)
    startSave(async () => {
      const result = await confirmStatement(businessId, statement.id)
      if (!result.ok) {
        setError(result.status === 409 ? t("review.duplicate") : t("review.saveFailed"))
        return
      }
      toast(t("review.saved"))
      router.refresh()
    })
  }

  return (
    <>
      <Link
        href="/statements"
        className="inline-flex min-h-11 items-center gap-1.5 self-start text-[15px] text-ink-2 underline-offset-4 hover:underline"
      >
        <ArrowLeft aria-hidden="true" className="size-4" strokeWidth={2} />
        {t("review.back")}
      </Link>

      <div className="flex flex-col gap-2">
        <h1 className="font-heading text-[30px] leading-[1.1] font-semibold tracking-[-0.02em] sm:text-[40px]">
          {name}
        </h1>
        <p className="flex flex-wrap items-center gap-2 text-[15px] text-ink-2">
          {t("review.period", { start: formatDate(statement.period_start), end: formatDate(statement.period_end) })}
          <Badge variant={saved ? "positive" : "warning"}>{t(`status.${statement.status}`)}</Badge>
        </p>
        <p className="max-w-2xl text-sm text-ink-2">{saved ? t("review.savedNote") : t("review.draftNote")}</p>
      </div>

      <Card>
        <CardContent className="flex flex-col gap-3">
          <h2 className="text-[17px] font-semibold">{t("review.totalsTitle")}</h2>
          <dl className="grid grid-cols-1 gap-x-8 gap-y-1 text-[15px] sm:grid-cols-2">
            {totals.map((key) => (
              <div key={key} className="flex items-baseline justify-between gap-4 border-b border-surface-muted py-1.5">
                <dt className="text-ink-2">{t(`totals.${key}`)}</dt>
                <dd className="font-semibold tabular-nums">{formatExactMoney(statement.totals[key])}</dd>
              </div>
            ))}
          </dl>
        </CardContent>
      </Card>

      <div className="flex flex-col gap-3">
        <h2 className="text-[17px] font-semibold sm:text-[19px]">{t("review.transactionsTitle")}</h2>
        <TransactionTable statement={statement} />
      </div>

      <div role="alert">{error && <p className="text-sm text-danger-text">{error}</p>}</div>
      <div className="flex flex-wrap gap-3">
        {!saved && (
          <Button type="button" onClick={save} disabled={pending} aria-busy={pending}>
            {pending ? t("review.saving") : t("review.save")}
          </Button>
        )}
        <DeleteStatementDialog
          businessId={businessId}
          importId={statement.id}
          trigger={
            <Button type="button" variant="secondary">
              {t("review.delete")}
            </Button>
          }
        />
      </div>

      {/* Sonner's own label is English with its hotkey ("Notifications alt+T"). */}
      <Toaster customAriaLabel={t("notifications")} />
    </>
  )
}
