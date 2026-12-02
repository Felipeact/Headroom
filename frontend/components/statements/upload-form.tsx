"use client"

import { useRouter } from "next/navigation"
import { useRef, useState, useTransition } from "react"
import { useTranslations } from "next-intl"
import { uploadStatement } from "@/app/(app)/statements/actions"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"

const MAX_BYTES = 10 * 1024 * 1024
// Statuses whose message the API writes for the owner (spec 17c): too large, not a PDF, a
// statement that does not add up, a duplicate. Anything else gets our own message.
const API_MESSAGE_STATUSES = new Set([409, 413, 415, 422])

// The upload form on the Statements page (spec 17c): one PDF, read and reconciled on the server.
export function UploadForm({ businessId }: { businessId: string }) {
  const t = useTranslations("Statements.upload")
  const router = useRouter()
  const input = useRef<HTMLInputElement>(null)
  const [error, setError] = useState<string | null>(null)
  const [pending, startUpload] = useTransition()

  function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const file = input.current?.files?.[0]
    if (!file) return setError(t("chooseFirst"))
    if (file.size > MAX_BYTES) return setError(t("tooLarge"))
    if (file.type !== "application/pdf" && !file.name.toLowerCase().endsWith(".pdf")) return setError(t("notPdf"))
    setError(null)
    const body = new FormData()
    body.append("file", file)
    startUpload(async () => {
      const result = await uploadStatement(businessId, body)
      if (result.ok) {
        router.push(`/statements/${result.importId}`)
        return
      }
      setError(API_MESSAGE_STATUSES.has(result.status) && result.detail ? result.detail : t("failed"))
    })
  }

  return (
    <form onSubmit={submit} noValidate className="flex flex-col gap-3 sm:max-w-xl">
      <div className="flex flex-col gap-1.5">
        <Label htmlFor="statement-file">{t("label")}</Label>
        <Input
          ref={input}
          id="statement-file"
          name="file"
          type="file"
          accept="application/pdf,.pdf"
          aria-describedby="statement-file-hint statement-file-error"
          aria-invalid={error ? true : undefined}
          disabled={pending}
          className="h-auto min-h-12 py-2.5"
        />
        <p id="statement-file-hint" className="text-sm text-ink-2">
          {t("hint")}
        </p>
        <div id="statement-file-error" role="alert">
          {error && (
            <p data-user-content className="text-sm text-danger-text">
              {error}
            </p>
          )}
        </div>
      </div>
      <Button type="submit" className="self-start" disabled={pending} aria-busy={pending}>
        {pending ? t("reading") : t("submit")}
      </Button>
    </form>
  )
}
