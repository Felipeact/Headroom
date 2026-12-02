"use client"

import Link from "next/link"
import { useTranslations } from "next-intl"
import { Badge } from "@/components/ui/badge"
import type { StatementImport } from "@/lib/api/statements"
import { formatDate } from "@/lib/format"

// On a phone each row becomes a block: the statement and its status, then the period and count.
const CELL = "px-3 py-3 max-sm:px-0 max-sm:py-0.5"

// One imported statement in the list on the Statements page (spec 17c).
export function StatementRow({ statement }: { statement: StatementImport }) {
  const t = useTranslations("Statements")
  const name = `${t(`types.${statement.statement_type}`)}, ${t("accountEnding", { mask: statement.account_mask })}`
  const period = t("review.period", {
    start: formatDate(statement.period_start),
    end: formatDate(statement.period_end),
  })

  return (
    <tr className="border-b border-surface-muted last:border-b-0 max-sm:grid max-sm:grid-cols-[1fr_auto] max-sm:gap-x-3 max-sm:py-3">
      <th scope="row" className={`${CELL} text-left font-semibold max-sm:order-1`}>
        <Link
          href={`/statements/${statement.id}`}
          aria-label={t("open", { statement: name })}
          className="inline-flex min-h-11 items-center underline-offset-4 hover:underline"
        >
          {name}
        </Link>
      </th>
      <td className={`${CELL} whitespace-nowrap text-ink-2 max-sm:order-3 max-sm:col-span-2 max-sm:text-sm`}>
        {period}
      </td>
      <td className={`${CELL} text-ink-2 max-sm:order-4 max-sm:col-span-2 max-sm:text-sm`}>
        {t("transactionCount", { count: statement.transaction_count })}
      </td>
      <td className={`${CELL} max-sm:order-2`}>
        <Badge variant={statement.status === "saved" ? "positive" : "warning"}>
          {t(`status.${statement.status}`)}
        </Badge>
      </td>
    </tr>
  )
}
