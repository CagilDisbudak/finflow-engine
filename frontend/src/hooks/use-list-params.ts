/**
 * Filter + pagination state stored in the URL (shareable, back-button friendly).
 * Filtre ve sayfalama durumunu URL'de tutar.
 */
import { useCallback, useMemo } from 'react'
import { useSearchParams } from 'react-router'

export function useListParams<K extends string>(keys: readonly K[], defaultPageSize = 20) {
  const [sp, setSp] = useSearchParams()
  const keyList = keys.join('|')

  const values = useMemo(() => {
    const out = {} as Record<K, string>
    for (const k of keyList.split('|') as K[]) out[k] = sp.get(k) ?? ''
    return out
  }, [sp, keyList])

  const page = Math.max(1, Number(sp.get('page') ?? '1') || 1)
  const pageSize = Math.min(100, Math.max(1, Number(sp.get('page_size') ?? String(defaultPageSize)) || defaultPageSize))

  const set = useCallback(
    (patch: Partial<Record<K | 'page' | 'page_size', string | number | null | undefined>>, resetPage = true) => {
      setSp(
        (prev) => {
          const next = new URLSearchParams(prev)
          for (const [k, v] of Object.entries(patch)) {
            if (v === undefined || v === null || v === '') next.delete(k)
            else next.set(k, String(v))
          }
          if (resetPage && !('page' in patch)) next.delete('page')
          return next
        },
        { replace: true },
      )
    },
    [setSp],
  )

  const setPage = useCallback((p: number) => set({ page: p > 1 ? p : null } as Partial<Record<K | 'page' | 'page_size', number | null>>, false), [set])
  const setPageSize = useCallback((s: number) => set({ page_size: s } as Partial<Record<K | 'page' | 'page_size', number>>), [set])
  const reset = useCallback(() => setSp(new URLSearchParams(), { replace: true }), [setSp])

  return { values, page, pageSize, set, setPage, setPageSize, reset }
}
