import { describe, expect, it } from 'vitest'
import en from './locales/en.json'
import tr from './locales/tr.json'

type Tree = { [k: string]: string | Tree }

function flatten(obj: Tree, prefix = ''): Map<string, string> {
  const out = new Map<string, string>()
  for (const [k, v] of Object.entries(obj)) {
    const key = prefix ? `${prefix}.${k}` : k
    if (typeof v === 'string') out.set(key, v)
    else for (const [kk, vv] of flatten(v, key)) out.set(kk, vv)
  }
  return out
}

const enFlat = flatten(en as Tree)
const trFlat = flatten(tr as Tree)
const vars = (s: string) => [...s.matchAll(/\{\{\s*(\w+)\s*\}\}/g)].map((m) => m[1]).sort()

describe('locale parity (en ↔ tr)', () => {
  it('has identical key sets', () => {
    const enKeys = [...enFlat.keys()].sort()
    const trKeys = [...trFlat.keys()].sort()
    expect(trKeys.filter((k) => !enFlat.has(k))).toEqual([])
    expect(enKeys.filter((k) => !trFlat.has(k))).toEqual([])
    expect(trKeys).toEqual(enKeys)
  })

  it('has no empty translations', () => {
    for (const [k, v] of [...enFlat, ...trFlat]) expect(v.trim(), k).not.toBe('')
  })

  it('uses the same interpolation variables in both languages', () => {
    for (const [k, v] of enFlat) expect(vars(trFlat.get(k) ?? ''), k).toEqual(vars(v))
  })

  it('contains every literal translation key referenced in the source', () => {
    const sources = import.meta.glob(['/src/**/*.{ts,tsx}', '!/src/**/*.test.{ts,tsx}'], { query: '?raw', import: 'default', eager: true }) as Record<string, string>
    expect(Object.keys(sources).length).toBeGreaterThan(40)
    const namespaces = new Set(Object.keys(en))
    const allKeys = [...enFlat.keys()]
    const missing: string[] = []
    for (const [file, src] of Object.entries(sources)) {
      for (const m of src.matchAll(/\bt\(\s*'([a-zA-Z]+(?:\.[A-Za-z0-9_-]+)+)'/g)) {
        const key = m[1] as string
        if (!namespaces.has(key.split('.')[0] as string)) continue
        if (!enFlat.has(key) && !allKeys.some((k) => k.startsWith(`${key}.`))) missing.push(`${key} (${file})`)
      }
    }
    expect(missing).toEqual([])
  })
})
