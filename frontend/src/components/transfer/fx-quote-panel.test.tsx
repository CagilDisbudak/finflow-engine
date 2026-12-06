import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { FxQuote } from '@/api/types'
import { FxQuotePanel } from './fx-quote-panel'

const quote = (secondsFromNow: number): FxQuote => ({
  id: 'q1', source_currency: 'USD', destination_currency: 'EUR', source_amount: '100.00', destination_amount: '91.54',
  rate: '0.91540000', mid_rate: '0.92000000', spread_bps: 50, fx_revenue: '0.46',
  expires_at: new Date(Date.now() + secondsFromNow * 1000).toISOString(), created_at: new Date().toISOString(),
})

describe('FxQuotePanel', () => {
  it('shows rate, received amount, spread and the remaining validity', () => {
    render(<FxQuotePanel quote={quote(42)} loading={false} error={null} onRefresh={vi.fn()} hasAmount />)
    expect(screen.getByText('1 USD = 0.9154 EUR')).toBeInTheDocument()
    expect(screen.getByText(/91\.54/)).toBeInTheDocument()
    expect(screen.getByText('0.50 % (0.46 EUR)')).toBeInTheDocument()
    expect(screen.getByText(/Price held for 4[12] s/)).toBeInTheDocument()
  })

  it('offers a refresh once the quote expired', async () => {
    const onRefresh = vi.fn()
    render(<FxQuotePanel quote={quote(-5)} loading={false} error={null} onRefresh={onRefresh} hasAmount />)
    expect(screen.getByText('Quote expired')).toBeInTheDocument()
    await userEvent.setup().click(screen.getByRole('button', { name: /Refresh quote/ }))
    expect(onRefresh).toHaveBeenCalledOnce()
  })

  it('asks for an amount first', () => {
    render(<FxQuotePanel loading={false} error={null} onRefresh={vi.fn()} hasAmount={false} />)
    expect(screen.getByText('Enter an amount to see the exchange rate.')).toBeInTheDocument()
  })
})
