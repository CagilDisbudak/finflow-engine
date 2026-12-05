/**
 * Token storage / Token saklama
 *
 * Trade-off (EN):
 *  - The ACCESS token (15 min TTL) lives only in memory. It is never written to storage, so
 *    an XSS payload cannot read it from localStorage after the fact and it disappears on reload.
 *  - The REFRESH token (7 days, rotated + blacklisted on every use) is kept in localStorage so
 *    that a page reload or a new tab can silently re-authenticate. localStorage is readable by
 *    any script running on the origin, so an XSS bug could exfiltrate it; the mitigations are a
 *    strict CSP (see nginx.conf), refresh rotation (a stolen token is invalidated by the next
 *    legitimate refresh) and server-side revocation on logout. The more secure alternative is an
 *    HttpOnly, SameSite=Strict cookie set by the identity service – the API contract (docs/api.md)
 *    returns the refresh token in the JSON body, so this educational client uses localStorage.
 *
 * Değerlendirme (TR):
 *  - ERİŞİM token'ı (15 dk) yalnızca bellekte tutulur; sayfa yenilenince kaybolur, depoya yazılmaz.
 *  - YENİLEME token'ı (7 gün, her kullanımda döndürülür) sayfa yenilemesinden sonra oturumu
 *    sürdürebilmek için localStorage'da tutulur. XSS durumunda okunabilir; bu risk sıkı CSP,
 *    token rotasyonu ve çıkışta sunucu tarafı iptal ile azaltılır. Daha güvenli seçenek HttpOnly
 *    çerezdir, ancak API sözleşmesi token'ı JSON gövdesinde döndürdüğü için localStorage kullanılır.
 */

export const REFRESH_STORAGE_KEY = 'finflow.refresh'

export interface TokenStore {
  getAccess(): string | null
  setAccess(token: string | null): void
  getRefresh(): string | null
  setRefresh(token: string | null): void
  clear(): void
}

function safeStorage(): Storage | null {
  try {
    return typeof window !== 'undefined' ? window.localStorage : null
  } catch {
    return null
  }
}

export function createTokenStore(storage: Storage | null = safeStorage()): TokenStore {
  let access: string | null = null // memory only / yalnızca bellek
  return {
    getAccess: () => access,
    setAccess: (token) => {
      access = token
    },
    getRefresh: () => {
      try {
        return storage?.getItem(REFRESH_STORAGE_KEY) ?? null
      } catch {
        return null
      }
    },
    setRefresh: (token) => {
      try {
        if (token) storage?.setItem(REFRESH_STORAGE_KEY, token)
        else storage?.removeItem(REFRESH_STORAGE_KEY)
      } catch {
        /* storage unavailable (private mode) – session lasts until reload */
      }
    },
    clear() {
      access = null
      this.setRefresh(null)
    },
  }
}

export const tokenStore = createTokenStore()
