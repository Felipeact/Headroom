import { auth } from "@clerk/nextjs/server"
import { notFound } from "next/navigation"
import { StatementReview } from "@/components/statements/statement-review"
import { StatementsError } from "@/components/statements/statements-error"
import { loadBusinesses } from "@/lib/api/businesses"
import { loadStatementImport } from "@/lib/api/statements"

// Review one imported statement (spec 17c): what was read, the totals, and Save or Delete.
export default async function StatementReviewPage({ params }: { params: Promise<{ importId: string }> }) {
  await auth.protect()
  const { importId } = await params
  const businesses = await loadBusinesses()
  const business = businesses?.[0]
  if (!business) return <StatementsError />
  const result = await loadStatementImport(business.id, importId)
  if (result.status === "not_found") notFound()
  if (result.status === "error") return <StatementsError />

  return <StatementReview businessId={business.id} statement={result.statement} />
}
