import "server-only"
import * as Sentry from "@sentry/nextjs"
import { authHeaders } from "@/lib/api/auth"
import { api } from "@/lib/api/client"
import type { components } from "@/lib/api/schema"

export type StatementImport = components["schemas"]["StatementImportOut"]
export type StatementImportDetail = components["schemas"]["StatementImportDetail"]

/** The business's imported statements (spec 17c), newest first, or null when the API call fails. */
export async function loadStatementImports(businessId: string): Promise<StatementImport[] | null> {
  try {
    const { data, response } = await api.GET("/v1/businesses/{business_id}/statement-imports", {
      params: { path: { business_id: businessId } },
      headers: await authHeaders(),
    })
    if (data) return data.items
    Sentry.captureMessage(`GET /v1/businesses/{business_id}/statement-imports returned ${response.status}`)
  } catch (error) {
    Sentry.captureException(error)
  }
  return null
}

export type StatementLoad =
  | { status: "ok"; statement: StatementImportDetail }
  | { status: "not_found" }
  | { status: "error" }

/** One import with its transactions. A missing or another business's import is `not_found`. */
export async function loadStatementImport(businessId: string, importId: string): Promise<StatementLoad> {
  try {
    const { data, response } = await api.GET("/v1/businesses/{business_id}/statement-imports/{import_id}", {
      params: { path: { business_id: businessId, import_id: importId } },
      headers: await authHeaders(),
    })
    if (data) return { status: "ok", statement: data }
    if (response.status === 404 || response.status === 422) return { status: "not_found" }
    Sentry.captureMessage(
      `GET /v1/businesses/{business_id}/statement-imports/{import_id} returned ${response.status}`,
    )
  } catch (error) {
    Sentry.captureException(error)
  }
  return { status: "error" }
}
