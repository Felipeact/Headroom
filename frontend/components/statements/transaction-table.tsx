"use client"

import { useTranslations } from "next-intl"
import type { StatementImportDetail } from "@/lib/api/statements"
import { formatDate, formatExactMoney } from "@/lib/format"

const HEAD = "px-3 py-3 text-xs font-semibold tracking-[0.06em] text-ink-3 uppercase"
const CELL = "px-3 py-2 max-sm:px-0 max-sm:py-0.5"

// What was read from the statement, line by line (spec 17c). Money is to the cent so each line
// can be checked against the bank's paper.
export function TransactionTable({ statement }: { statement: StatementImportDetail }) {
  const t = useTranslations("Statements.review")

  if (statement.transactions.length === 0) {
    return <p className="text-sm text-ink-2">{t("noTransactions")}</p>
  }

  return (
    <section
      aria-label={t("tableLabel")}
      className="rounded-[14px] border border-border bg-surface px-4 py-1 sm:px-6 sm:py-2.5"
    >
      <table className="w-full border-collapse text-[15px]">
        <thead className="max-sm:sr-only">
          <tr className="border-b border-border">
            <th scope="col" className={`${HEAD} text-left`}>
              {t("columns.date")}
            </th>
            <th scope="col" className={`${HEAD} text-left`}>
              {t("columns.description")}
            </th>
            <th scope="col" className={`${HEAD} text-right`}>
              {t("columns.amount")}
            </th>
          </tr>
        </thead>
        <tbody>
          {statement.transactions.map((line) => (
            <tr
              key={line.position}
              className="border-b border-surface-muted last:border-b-0 max-sm:grid max-sm:grid-cols-[1fr_auto] max-sm:gap-x-3 max-sm:py-3"
            >
              <td className={`${CELL} whitespace-nowrap text-ink-2 max-sm:order-2 max-sm:text-sm`}>
                {formatDate(line.occurred_on)}
                {line.posted_on && line.posted_on !== line.occurred_on && (
                  <span className="ml-2 text-ink-3">{t("posted", { date: formatDate(line.posted_on) })}</span>
                )}
              </td>
              <td data-user-content className={`${CELL} max-sm:order-1 max-sm:font-semibold`}>
                {line.description}
              </td>
              <td
                className={`${CELL} text-right font-semibold whitespace-nowrap tabular-nums max-sm:order-1 ${
                  line.amount_cents > 0 ? "text-positive" : ""
                }`}
              >
                {formatExactMoney(line.amount_cents, line.currency)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  )
}
