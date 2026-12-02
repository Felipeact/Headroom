import { auth } from "@clerk/nextjs/server"
import { Statements } from "@/components/statements/statements"
import { StatementsError } from "@/components/statements/statements-error"
import { loadBusinesses } from "@/lib/api/businesses"
import { loadStatementImports } from "@/lib/api/statements"

// Import statements (spec 17c): upload a PDF, then review what was read before it is saved.
export default async function StatementsPage() {
  await auth.protect()
  const businesses = await loadBusinesses()
  const business = businesses?.[0]
  if (!business) return <StatementsError />
  const imports = await loadStatementImports(business.id)
  if (!imports) return <StatementsError />

  return <Statements businessId={business.id} imports={imports} />
}
