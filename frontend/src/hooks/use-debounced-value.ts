import { useEffect, useState } from 'react'

/** Returns `value` after it stopped changing for `delayMs`. */
export function useDebouncedValue<T>(value: T, delayMs = 400): T {
  const [debounced, setDebounced] = useState(value)
  useEffect(() => {
    const h = setTimeout(() => setDebounced(value), delayMs)
    return () => clearTimeout(h)
  }, [value, delayMs])
  return debounced
}
