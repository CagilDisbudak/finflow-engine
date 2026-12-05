import { describe, expect, it } from 'vitest'
import {
  AMOUNT_REGEX,
  addAmounts,
  compareAmounts,
  formatMoney,
  fromMinorUnits,
  isZeroAmount,
  normalizeAmount,
  subtractAmounts,
  toMinorUnits,
  validateAmount,
} from './money'

describe('AMOUNT_REGEX / validateAmount', () => {
  it.each([
    ['200', null],
    ['200.5', null],
    ['200.50', null],
    ['0.01', null],
    ['1000000000.00', null],
    ['9999999999', 'max'],
    ['1000000000.01', 'max'],
    ['', 'required'],
    ['   ', 'required'],
    ['0', 'positive'],
    ['0.00', 'positive'],
    ['abc', 'format'],
    ['1,000.00', 'format'],
    ['1.234', 'format'],
    ['-5', 'format'],
    ['1e3', 'format'],
    ['.50', 'format'],
    ['12345678901', 'format'],
  ])('validateAmount(%j) → %s', (input, expected) => {
    expect(validateAmount(input)).toBe(expected)
  })

  it('accepts exactly ^\\d{1,10}(\\.\\d{1,2})?$', () => {
    expect(AMOUNT_REGEX.test('1234567890.12')).toBe(true)
    expect(AMOUNT_REGEX.test('12345678901')).toBe(false)
  })

  it('applies a custom maximum (customer deposit limit)', () => {
    expect(validateAmount('50000.00', '50000.00')).toBeNull()
    expect(validateAmount('50000.01', '50000.00')).toBe('max')
  })
})

describe('minor-unit arithmetic (no floats)', () => {
  it('converts strings to BigInt minor units and back', () => {
    expect(toMinorUnits('200')).toBe(20000n)
    expect(toMinorUnits('200.5')).toBe(20050n)
    expect(toMinorUnits('0.07')).toBe(7n)
    expect(toMinorUnits('1.2300')).toBe(123n) // NUMERIC(20,4) values
    expect(toMinorUnits('-12.34')).toBe(-1234n)
    expect(fromMinorUnits(20050n)).toBe('200.50')
    expect(fromMinorUnits(-5n)).toBe('-0.05')
  })

  it('avoids the classic 0.1 + 0.2 float error', () => {
    expect(addAmounts('0.10', '0.20')).toBe('0.30')
    expect(subtractAmounts('200.00', '0.01')).toBe('199.99')
  })

  it('normalizes and compares', () => {
    expect(normalizeAmount('12.5')).toBe('12.50')
    expect(compareAmounts('10.00', '9.99')).toBe(1)
    expect(compareAmounts('10', '10.00')).toBe(0)
    expect(compareAmounts('0.01', '0.10')).toBe(-1)
    expect(isZeroAmount('0.0000')).toBe(true)
    expect(isZeroAmount('0.01')).toBe(false)
  })

  it('rejects invalid input', () => {
    expect(() => toMinorUnits('12,5')).toThrow()
  })
})

describe('formatMoney', () => {
  it('formats with the English locale', () => {
    expect(formatMoney('1234.5', 'USD', 'en')).toBe('$1,234.50')
  })

  it('formats with the Turkish locale', () => {
    const s = formatMoney('1234.5', 'TRY', 'tr')
    expect(s).toContain('1.234,50')
    expect(s).toContain('₺')
  })

  it('formats decimal strings exactly, beyond Number precision', () => {
    // 2^53 + 1 cannot be represented as a JS number; string formatting keeps it exact.
    expect(formatMoney('9007199254740993.01', 'USD', 'en')).toBe('$9,007,199,254,740,993.01')
  })

  it('shows signs on request and handles empty values', () => {
    expect(formatMoney('-5.00', 'EUR', 'en', { signed: true })).toBe('-€5.00')
    expect(formatMoney('5.00', 'EUR', 'en', { signed: true })).toBe('+€5.00')
    expect(formatMoney(null, 'EUR', 'en')).toBe('—')
  })
})
