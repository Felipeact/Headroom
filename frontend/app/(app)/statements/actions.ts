"use server"

import * as Sentry from "@sentry/nextjs"
import { revalidatePath } from "next/cache"
import { authHeaders } from "@/lib/api/auth"
import { api } from "@/lib/api/client"

export type UploadResult = { ok: true; importId: string } | { ok: false; status: number; detail: string | null }
export type SaveResult = { ok: true } | { ok: false; status: number; detail: string | null }

const PAGE = "/statements"
// Matches the API's limit; the API is the one that enforces it.
const MAX_BYTES = 10 * 1024 * 1024

// Statement imports (spec 17c). Each action forwards the IDs and the file; the API checks that the
// caller belongs to the business and that the import is theirs. A statement's text is never
// logged or sent to Sentry: only the status code goes.

function detailOf(error: unknown): string | null {
  return typeof error === "object" && error !== null && "detail" in error && typeof error.detail === "string"
    ? error.detail
    : null
}

/** Send a statement PDF to be read and reconciled; on success the draft's ID. */
export async function uploadStatement(businessId: string, formData: FormData): Promise<UploadResult> {
  const file = formData.get("file")
  if (!(file instanceof File) || file.size === 0) return { ok: false, status: 422, detail: null }
  if (file.size > MAX_BYTES) return { ok: false, status: 413, detail: null }
  const path = "/v1/businesses/{business_id}/statement-imports"
  try {
    const body = new FormData()
    body.append("file", file, "statement.pdf")
    const { data, response, error } = await api.POST(path, {
      params: { path: { business_id: businessId } },
      // The file travels as multipart; the typed body only names the field.
      body: { file: "" },
      bodySerializer: () => body,
      headers: await authHeaders(),
    })
    if (response.status !== 201 || !data) {
      if (response.status >= 500) Sentry.captureMessage(`POST ${path} returned ${response.status}`)
      return { ok: false, status: response.status, detail: detailOf(error) }
    }
    revalidatePath(PAGE)
    return { ok: true, importId: data.id }
  } catch (error) {
    Sentry.captureException(error)
    return { ok: false, status: 0, detail: null }
  }
}

/** Save a draft so its transactions count. */
export async function confirmStatement(businessId: string, importId: string): Promise<SaveResult> {
  const path = "/v1/businesses/{business_id}/statement-imports/{import_id}/confirm"
  try {
    const { response, error } = await api.POST(path, {
      params: { path: { business_id: businessId, import_id: importId } },
      headers: await authHeaders(),
    })
    if (response.status !== 200) {
      if (response.status >= 500) Sentry.captureMessage(`POST ${path} returned ${response.status}`)
      return { ok: false, status: response.status, detail: detailOf(error) }
    }
    revalidatePath(PAGE)
    revalidatePath(`${PAGE}/${importId}`)
    return { ok: true }
  } catch (error) {
    Sentry.captureException(error)
    return { ok: false, status: 0, detail: null }
  }
}

/** Delete an import and its transactions. */
export async function deleteStatement(businessId: string, importId: string): Promise<SaveResult> {
  const path = "/v1/businesses/{business_id}/statement-imports/{import_id}"
  try {
    const { response, error } = await api.DELETE(path, {
      params: { path: { business_id: businessId, import_id: importId } },
      headers: await authHeaders(),
    })
    if (response.status !== 204) {
      if (response.status >= 500) Sentry.captureMessage(`DELETE ${path} returned ${response.status}`)
      return { ok: false, status: response.status, detail: detailOf(error) }
    }
    revalidatePath(PAGE)
    return { ok: true }
  } catch (error) {
    Sentry.captureException(error)
    return { ok: false, status: 0, detail: null }
  }
}
