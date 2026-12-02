import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { NextIntlClientProvider } from 'next-intl'
import { beforeEach, describe, expect, test, vi } from 'vitest'
import { confirmStatement, deleteStatement, uploadStatement } from '@/app/(app)/statements/actions'
import Loading from '@/app/(app)/statements/loading'
import StatementsPage from '@/app/(app)/statements/page'
import StatementReviewPage from '@/app/(app)/statements/[importId]/page'
import { api } from '@/lib/api/client'
import type { components } from '@/lib/api/schema'
import messages from '@/messages/en.json'

vi.mock('server-only', () => ({}))
vi.mock('@/lib/api/client', () => ({ api: { GET: vi.fn() } }))
vi.mock('@/lib/api/auth', () => ({
  authHeaders: vi.fn().mockResolvedValue({ Authorization: 'Bearer tok_test' }),
}))
vi.mock('@clerk/nextjs/server', () => ({ auth: { protect: vi.fn().mockResolvedValue({}) } }))
vi.mock('@sentry/nextjs', () => ({ captureException: vi.fn(), captureMessage: vi.fn() }))
vi.mock('@/app/(app)/statements/actions', () => ({
  uploadStatement: vi.fn(),
  confirmStatement: vi.fn(),
  deleteStatement: vi.fn(),
}))
const push = vi.fn()
const refresh = vi.fn()
const notFound = vi.fn(() => {
  throw new Error('NEXT_NOT_FOUND')
})
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push, refresh }),
  usePathname: () => '/statements',
  notFound: () => notFound(),
}))

type Imported = components['schemas']['StatementImportOut']
type Detail = components['schemas']['StatementImportDetail']

const COPY = messages.Statements
const BUSINESS = '6f1c2b0e-0000-4000-8000-000000000001'
const IMPORT = '6f1c2b0e-0000-4000-8000-0000000000b1'

const CHEQUING: Imported = {
  id: IMPORT,
  statement_type: 'chequing_rbc',
  account_mask: '4567',
  period_start: '2026-10-23',
  period_end: '2026-11-24',
  currency: 'CAD',
  status: 'draft',
  totals: { opening_cents: 119257, deposits_cents: 1506275, withdrawals_cents: 1619052, closing_cents: 6480 },
  transaction_count: 2,
  created_at: '2026-12-01T10:00:00Z',
  confirmed_at: null,
}
const DETAIL: Detail = {
  ...CHEQUING,
  transactions: [
    {
      position: 0,
      occurred_on: '2026-10-26',
      posted_on: null,
      description: 'Invented grocer',
      amount_cents: -458,
      currency: 'CAD',
      balance_cents: null,
    },
    {
      position: 1,
      occurred_on: '2026-10-27',
      posted_on: null,
      description: 'Invented payroll',
      amount_cents: 150000,
      currency: 'CAD',
      balance_cents: 250000,
    },
  ],
}

function wrap(tree: React.ReactNode) {
  return (
    <NextIntlClientProvider locale="en" messages={messages}>
      {tree}
    </NextIntlClientProvider>
  )
}

function serveList(items: Imported[] | null) {
  vi.mocked(api.GET).mockImplementation(((path: string) => {
    if (path === '/v1/businesses') {
      return Promise.resolve({
        data: { items: [{ id: BUSINESS, name: 'Harbor Street Plumbing', time_zone: 'America/Toronto' }] },
        response: new Response(null, { status: 200 }),
      })
    }
    return Promise.resolve(
      items
        ? { data: { items }, response: new Response(null, { status: 200 }) }
        : { data: undefined, response: new Response(null, { status: 500 }) },
    )
  }) as never)
}

function serveDetail(status: number, detail: Detail | null) {
  vi.mocked(api.GET).mockImplementation(((path: string) => {
    if (path === '/v1/businesses') {
      return Promise.resolve({
        data: { items: [{ id: BUSINESS, name: 'Harbor Street Plumbing', time_zone: 'America/Toronto' }] },
        response: new Response(null, { status: 200 }),
      })
    }
    return Promise.resolve({ data: detail ?? undefined, response: new Response(null, { status }) })
  }) as never)
}

async function renderList(items: Imported[] | null) {
  serveList(items)
  return render(wrap(await StatementsPage()))
}

async function renderReview(detail: Detail) {
  serveDetail(200, detail)
  return render(wrap(await StatementReviewPage({ params: Promise.resolve({ importId: IMPORT }) })))
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('statements list', () => {
  test('shows the empty state with the upload form above it', async () => {
    await renderList([])
    expect(screen.getByRole('heading', { level: 1, name: COPY.title })).toBeDefined()
    expect(screen.getByLabelText(COPY.upload.label)).toBeDefined()
    expect(screen.getByRole('heading', { name: COPY.emptyTitle })).toBeDefined()
    expect(screen.queryByRole('table')).toBeNull()
  })

  test('lists each statement with its type, last four digits, period and status', async () => {
    await renderList([CHEQUING, { ...CHEQUING, id: 'b2', statement_type: 'visa_rbc', account_mask: '6666', status: 'saved' }])
    const rows = within(screen.getByRole('table')).getAllByRole('row').slice(1)
    expect(rows).toHaveLength(2)
    expect(within(rows[0]).getByText('RBC chequing, ending in 4567')).toBeDefined()
    expect(within(rows[0]).getByText('Oct 23 to Nov 24')).toBeDefined()
    expect(within(rows[0]).getByText('2 transactions')).toBeDefined()
    expect(within(rows[0]).getByText(COPY.status.draft)).toBeDefined()
    expect(within(rows[1]).getByText(COPY.status.saved)).toBeDefined()
    expect(within(rows[0]).getByRole('link').getAttribute('href')).toBe(`/statements/${IMPORT}`)
  })

  test('shows the error state with Try again when the list cannot load', async () => {
    await renderList(null)
    expect(screen.getByText(COPY.loadFailed)).toBeDefined()
    expect(screen.getByRole('button', { name: messages.States.tryAgain })).toBeDefined()
    expect(screen.queryByLabelText(COPY.upload.label)).toBeNull()
  })

  test('the loading state is announced', () => {
    render(wrap(<Loading />))
    expect(screen.getByRole('status', { name: messages.States.loading })).toBeDefined()
  })
})

describe('upload form', () => {
  const pdf = () => new File(['%PDF-1.4'], 'statement.pdf', { type: 'application/pdf' })

  function choose(file: File) {
    fireEvent.change(screen.getByLabelText(COPY.upload.label), { target: { files: [file] } })
  }

  function submit() {
    fireEvent.click(screen.getByRole('button', { name: COPY.upload.submit }))
  }

  test('asks for a file first', async () => {
    await renderList([])
    fireEvent.click(screen.getByRole('button', { name: COPY.upload.submit }))
    expect(screen.getByRole('alert').textContent).toContain(COPY.upload.chooseFirst)
    expect(uploadStatement).not.toHaveBeenCalled()
  })

  test('refuses a file that is not a PDF without calling the server', async () => {
    await renderList([])
    choose(new File(['x'], 'notes.txt', { type: 'text/plain' }))
    submit()
    expect(screen.getByRole('alert').textContent).toContain(COPY.upload.notPdf)
    expect(uploadStatement).not.toHaveBeenCalled()
  })

  test('refuses a file over 10 MB without calling the server', async () => {
    await renderList([])
    const big = pdf()
    Object.defineProperty(big, 'size', { value: 10 * 1024 * 1024 + 1 })
    choose(big)
    submit()
    expect(screen.getByRole('alert').textContent).toContain(COPY.upload.tooLarge)
    expect(uploadStatement).not.toHaveBeenCalled()
  })

  test('opens the review page after a successful upload', async () => {
    vi.mocked(uploadStatement).mockResolvedValue({ ok: true, importId: IMPORT })
    await renderList([])
    choose(pdf())
    submit()
    await waitFor(() => expect(push).toHaveBeenCalledWith(`/statements/${IMPORT}`))
    expect(vi.mocked(uploadStatement).mock.calls[0][0]).toBe(BUSINESS)
  })

  test("shows the API's own message when a statement does not add up", async () => {
    vi.mocked(uploadStatement).mockResolvedValue({ ok: false, status: 422, detail: 'The rows do not add up.' })
    await renderList([])
    choose(pdf())
    submit()
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('The rows do not add up.'))
    expect(push).not.toHaveBeenCalled()
  })

  test('shows our own message when the server is unreachable', async () => {
    vi.mocked(uploadStatement).mockResolvedValue({ ok: false, status: 0, detail: null })
    await renderList([])
    choose(pdf())
    submit()
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain(COPY.upload.failed))
  })
})

describe('statement review', () => {
  test('shows the totals and every line to the cent', async () => {
    await renderReview(DETAIL)
    expect(screen.getByRole('heading', { level: 1 }).textContent).toBe('RBC chequing, ending in 4567')
    expect(screen.getByText(COPY.review.draftNote)).toBeDefined()
    const totals = screen.getByText(COPY.review.totalsTitle).closest('div') as HTMLElement
    expect(within(totals).getByText('$1,192.57')).toBeDefined()
    expect(within(totals).getByText('$64.80')).toBeDefined()
    const rows = within(screen.getByRole('table')).getAllByRole('row').slice(1)
    expect(within(rows[0]).getByText('−$4.58')).toBeDefined()
    expect(within(rows[1]).getByText('$1,500.00')).toBeDefined()
    expect(within(rows[0]).getByText('Invented grocer')).toBeDefined()
  })

  test('a draft can be saved; the page refreshes and says so', async () => {
    vi.mocked(confirmStatement).mockResolvedValue({ ok: true })
    await renderReview(DETAIL)
    fireEvent.click(screen.getByRole('button', { name: COPY.review.save }))
    await waitFor(() => expect(refresh).toHaveBeenCalled())
    expect(confirmStatement).toHaveBeenCalledWith(BUSINESS, IMPORT)
  })

  test('saving a statement that is already saved elsewhere explains why', async () => {
    vi.mocked(confirmStatement).mockResolvedValue({ ok: false, status: 409, detail: 'x' })
    await renderReview(DETAIL)
    fireEvent.click(screen.getByRole('button', { name: COPY.review.save }))
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain(COPY.review.duplicate))
    expect(refresh).not.toHaveBeenCalled()
  })

  test('a failed save keeps the draft and says so', async () => {
    vi.mocked(confirmStatement).mockResolvedValue({ ok: false, status: 500, detail: null })
    await renderReview(DETAIL)
    fireEvent.click(screen.getByRole('button', { name: COPY.review.save }))
    await waitFor(() => expect(screen.getByText(COPY.review.saveFailed)).toBeDefined())
  })

  test('a saved statement has no Save button, only Delete', async () => {
    await renderReview({ ...DETAIL, status: 'saved', confirmed_at: '2026-12-01T12:00:00Z' })
    expect(screen.queryByRole('button', { name: COPY.review.save })).toBeNull()
    expect(screen.getByText(COPY.review.savedNote)).toBeDefined()
    expect(screen.getByRole('button', { name: COPY.review.delete })).toBeDefined()
  })

  test('Delete asks first, and only the confirm button deletes', async () => {
    vi.mocked(deleteStatement).mockResolvedValue({ ok: true })
    await renderReview(DETAIL)
    fireEvent.click(screen.getByRole('button', { name: COPY.review.delete }))
    expect(deleteStatement).not.toHaveBeenCalled()
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(within(dialog).getByRole('button', { name: COPY.deleteDialog.confirm }))
    await waitFor(() => expect(deleteStatement).toHaveBeenCalledWith(BUSINESS, IMPORT))
    await waitFor(() => expect(push).toHaveBeenCalledWith('/statements'))
  })

  test('a statement with no lines says so', async () => {
    await renderReview({ ...DETAIL, transaction_count: 0, transactions: [] })
    expect(screen.getByText(COPY.review.noTransactions)).toBeDefined()
    expect(screen.queryByRole('table')).toBeNull()
  })

  test('another business or a missing import is a 404 page', async () => {
    serveDetail(404, null)
    await expect(StatementReviewPage({ params: Promise.resolve({ importId: IMPORT }) })).rejects.toThrow(
      'NEXT_NOT_FOUND',
    )
  })

  test('an API failure shows the error state', async () => {
    serveDetail(500, null)
    render(wrap(await StatementReviewPage({ params: Promise.resolve({ importId: IMPORT }) })))
    expect(screen.getByText(COPY.loadFailed)).toBeDefined()
  })
})
