"use client"

import { useRouter } from "next/navigation"
import { useState, useTransition, type ReactNode } from "react"
import { useTranslations } from "next-intl"
import { toast } from "sonner"
import { deleteStatement } from "@/app/(app)/statements/actions"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog"

// "Delete statement" (spec 17c): asks first, because it can't be undone. On success the owner
// goes back to the list.
export function DeleteStatementDialog({
  businessId,
  importId,
  trigger,
}: {
  businessId: string
  importId: string
  trigger: ReactNode
}) {
  const t = useTranslations("Statements.deleteDialog")
  const router = useRouter()
  const [open, setOpen] = useState(false)
  const [failed, setFailed] = useState(false)
  const [pending, startDelete] = useTransition()

  function confirm() {
    setFailed(false)
    startDelete(async () => {
      const result = await deleteStatement(businessId, importId)
      if (!result.ok) {
        setFailed(true)
        return
      }
      setOpen(false)
      toast(t("deleted"))
      router.push("/statements")
    })
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        setOpen(next)
        if (!next) setFailed(false)
      }}
    >
      <DialogTrigger asChild>{trigger}</DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t("title")}</DialogTitle>
          <DialogDescription>{t("body")}</DialogDescription>
        </DialogHeader>
        <div role="alert">{failed && <p className="text-sm text-danger-text">{t("failed")}</p>}</div>
        <DialogFooter>
          <DialogClose asChild>
            <Button type="button" variant="secondary" disabled={pending}>
              {t("cancel")}
            </Button>
          </DialogClose>
          <Button type="button" variant="destructive" disabled={pending} aria-busy={pending} onClick={confirm}>
            {pending ? t("deleting") : t("confirm")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
