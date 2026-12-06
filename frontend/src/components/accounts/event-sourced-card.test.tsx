import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { reportsApi } from '@/api/services/reporting'
import type { Account, AccountStreamState } from '@/api/types'
import { EventSourcedCard } from './event-sourced-card'

const account = { id: 'acc-1', currency: 'USD', status: 'ACTIVE' } as Account
const now: AccountStreamState = {
  account_id: 'acc-1', as_of: null, currency: 'USD', status: 'ACTIVE', balance: '1000.0000', available: '800.0000',
  reserved: '200.0000', version: 28, snapshot_seq: 25, events_replayed: 3, opened_at: null, last_event_at: null,
}

function renderCard() {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <EventSourcedCard account={account} />
    </QueryClientProvider>,
  )
}

describe('EventSourcedCard / olay kaynaklı bakiye kartı', () => {
  it('shows the folded balance, the snapshot used and the stream events', async () => {
    vi.spyOn(reportsApi, 'accountState').mockResolvedValue(now)
    vi.spyOn(reportsApi, 'accountEvents').mockResolvedValue({ items: [
      { seq: 28, kind: 'DEBITED', amount: '200.0000', currency: 'USD', status: null, source_event_type: 'funds.captured',
        source_event_id: 'e1', payment_id: 'p1', occurred_at: '2026-12-06T10:00:00Z' },
    ] })
    renderCard()
    expect(await screen.findByText('Snapshot #25 + 3 events replayed')).toBeInTheDocument()
    expect(screen.getByText('funds.captured')).toBeInTheDocument()
    expect(screen.getByText('Debited')).toBeInTheDocument()
  })

  it('asks the API for the state at the chosen moment', async () => {
    const spy = vi.spyOn(reportsApi, 'accountState').mockResolvedValue(now)
    vi.spyOn(reportsApi, 'accountEvents').mockResolvedValue({ items: [] })
    renderCard()
    await screen.findByText('Snapshot #25 + 3 events replayed')
    const input = screen.getByLabelText('As of')
    await userEvent.setup().type(input, '2026-12-01T09:30')
    await waitFor(() => expect(spy).toHaveBeenLastCalledWith('acc-1', new Date('2026-12-01T09:30').toISOString()))
  })
})
