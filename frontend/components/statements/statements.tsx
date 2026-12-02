"use client"

import { FileText } from "lucide-react"
import { useTranslations } from "next-intl"
import { StatementRow } from "@/components/statements/statement-row"
import { UploadForm } from "@/components/statements/upload-form"
import { Card, CardContent } from "@/components/ui/card"
import type { StatementImport } from "@/lib/api/statements"

const HEAD = "px-3 py-3 text-xs font-semibold tracking-[0.06em] text-ink-3 uppercase"

// Import statements (spec 17c): the upload form, then every statement imported so far.
export function Statements({ businessId, imports }: { businessId: string; imports: StatementImport[] }) {
  const t = useTranslations("Statements")

  return (
    <>
      <div className="flex flex-col gap-1.5">
        <h1 className="font-heading text-[30px] leading-[1.1] font-semibold tracking-[-0.02em] sm:text-[40px]">
          {t("title")}
        </h1>
        <p className="max-w-2xl text-[15px] text-ink-2">{t("intro")}</p>
      </div>

      <UploadForm businessId={businessId} />

      {imports.length === 0 ? (
        <Card>
          <CardContent className="flex flex-col items-start gap-3">
            <FileText aria-hidden="true" className="size-7 text-ink-2" strokeWidth={1.6} />
            <h2 className="text-[17px] font-semibold sm:text-[19px]">{t("emptyTitle")}</h2>
            <p className="text-sm leading-normal text-ink-2">{t("emptyBody")}</p>
          </CardContent>
        </Card>
      ) : (
        <section
          aria-label={t("tableLabel")}
          className="rounded-[14px] border border-border bg-surface px-4 py-1 sm:px-6 sm:py-2.5"
        >
          <table className="w-full border-collapse text-[15px]">
            <thead className="max-sm:sr-only">
              <tr className="border-b border-border">
                <th scope="col" className={`${HEAD} text-left`}>
                  {t("columns.statement")}
                </th>
                <th scope="col" className={`${HEAD} text-left`}>
                  {t("columns.period")}
                </th>
                <th scope="col" className={`${HEAD} text-left`}>
                  {t("columns.rows")}
                </th>
                <th scope="col" className={`${HEAD} text-left`}>
                  {t("columns.status")}
                </th>
              </tr>
            </thead>
            <tbody>
              {imports.map((statement) => (
                <StatementRow key={statement.id} statement={statement} />
              ))}
            </tbody>
          </table>
        </section>
      )}
    </>
  )
}
