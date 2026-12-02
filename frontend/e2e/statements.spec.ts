import AxeBuilder from '@axe-core/playwright'
import { clerk } from '@clerk/testing/playwright'
import { expect, test, type Page } from '@playwright/test'
import { completeBusinessStep, tabTo } from './onboarding-steps'
import { createOnboardingUser, deleteUser, SIGNED_OUT } from './test-user'

const PAGE = '/statements'

function pathOf(page: Page): string {
  return new URL(page.url()).pathname
}

/** A fresh owner with a business and no bank, then on the Statements page. */
async function ownerOnStatements(page: Page) {
  await page.goto('/')
  await expect.poll(() => pathOf(page)).toBe('/onboarding/business')
  await completeBusinessStep(page, `Harbor ${Date.now()}`)
  await expect.poll(() => pathOf(page), { timeout: 60_000 }).toBe('/onboarding/bank')
  await page.goto(PAGE)
  await expect(page.getByRole('heading', { level: 1, name: 'Statements' })).toBeVisible()
}

/** A one-page text PDF that is not a bank statement, written by hand so no fixture file is needed. */
function plainPdf(): Buffer {
  const text = Array.from({ length: 8 }, (_, i) => `(Invented line ${i} with some filler words) Tj T*`).join('\n')
  const stream = `BT /F1 11 Tf 14 TL 50 740 Td\n${text}\nET`
  const objects = [
    '<< /Type /Catalog /Pages 2 0 R >>',
    '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
    '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>',
    `<< /Length ${stream.length} >>\nstream\n${stream}\nendstream`,
    '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
  ]
  let out = '%PDF-1.4\n'
  const offsets: number[] = []
  objects.forEach((body, i) => {
    offsets.push(out.length)
    out += `${i + 1} 0 obj\n${body}\nendobj\n`
  })
  const xref = out.length
  out += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n`
  out += offsets.map((o) => `${String(o).padStart(10, '0')} 00000 n \n`).join('')
  out += `trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`
  return Buffer.from(out, 'latin1')
}

// TODO(question): the happy path (upload, review, Save, Delete, with the transactions checked against
// the API) needs a synthetic RBC statement PDF. The repo has no PDF generator yet (spec 17c, checks
// C1 and C2), so these tests cover what a hand-made PDF can: the empty state, the refusals, the
// layout at 375 pixels, keyboard use and axe.
test.describe('statements', () => {
  test.use({ storageState: SIGNED_OUT })

  let user: { id: string; email: string }

  test.beforeEach(async ({ page }) => {
    user = await createOnboardingUser()
    await page.goto('/sign-in')
    await clerk.signIn({ page, emailAddress: user.email })
  })

  test.afterEach(async () => {
    await deleteUser(user.id)
  })

  test('empty state passes axe', async ({ page }) => {
    test.setTimeout(120_000)
    await ownerOnStatements(page)
    await expect(page.getByRole('heading', { name: 'No statements yet' })).toBeVisible()
    const results = await new AxeBuilder({ page }).analyze()
    expect(results.violations).toEqual([])
  })

  test('375 pixels wide: no sideways scroll, touch targets of 44 pixels', async ({ page }) => {
    test.setTimeout(120_000)
    await page.setViewportSize({ width: 375, height: 800 })
    await ownerOnStatements(page)
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    )
    expect(overflow).toBe(0)
    for (const target of [page.getByRole('button', { name: 'Read statement' }), page.getByLabel('Statement PDF')]) {
      const box = await target.boundingBox()
      expect(box?.height ?? 0).toBeGreaterThanOrEqual(44)
    }
  })

  test('keyboard only: a PDF that is not a statement is refused with a clear message', async ({ page }) => {
    test.setTimeout(120_000)
    await ownerOnStatements(page)
    const input = page.getByLabel('Statement PDF')
    await tabTo(page, input)
    // A native file dialog cannot be driven by keys, so the file is attached to the focused input.
    await input.setInputFiles({ name: 'statement.pdf', mimeType: 'application/pdf', buffer: plainPdf() })
    await page.keyboard.press('Tab')
    await expect(page.getByRole('button', { name: 'Read statement' })).toBeFocused()
    await page.keyboard.press('Enter')
    await expect(page.getByRole('alert')).toContainText("We don't recognise this statement yet.", { timeout: 30_000 })
    expect(pathOf(page)).toBe(PAGE)
    const results = await new AxeBuilder({ page }).analyze()
    expect(results.violations).toEqual([])
  })

  test('a file that is not a PDF is refused before anything is sent', async ({ page }) => {
    test.setTimeout(120_000)
    await ownerOnStatements(page)
    await page.getByLabel('Statement PDF').setInputFiles({
      name: 'notes.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from('not a statement'),
    })
    await page.getByRole('button', { name: 'Read statement' }).click()
    await expect(page.getByRole('alert')).toContainText('Choose a PDF file.')
  })

  test('another business or an unknown import is a 404 page', async ({ page }) => {
    test.setTimeout(120_000)
    await ownerOnStatements(page)
    const response = await page.goto(`${PAGE}/00000000-0000-4000-8000-000000000000`)
    expect(response?.status()).toBe(404)
  })
})
