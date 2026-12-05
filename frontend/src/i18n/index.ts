/**
 * i18n bootstrap (react-i18next) – English & Turkish.
 * Uluslararasılaştırma kurulumu – İngilizce ve Türkçe.
 *
 * The chosen language is persisted in localStorage ("finflow.lang") and mirrored to <html lang>.
 */
import i18n from 'i18next'
import { initReactI18next } from 'react-i18next'
import { LANGUAGES, type Language } from '@/api/types'
import en from './locales/en.json'
import tr from './locales/tr.json'

export const LANGUAGE_STORAGE_KEY = 'finflow.lang'

export function isLanguage(value: unknown): value is Language {
  return typeof value === 'string' && (LANGUAGES as readonly string[]).includes(value)
}

export function storedLanguage(): Language | null {
  try {
    const v = localStorage.getItem(LANGUAGE_STORAGE_KEY)
    return isLanguage(v) ? v : null
  } catch {
    return null
  }
}

export function detectLanguage(): Language {
  const stored = storedLanguage()
  if (stored) return stored
  const nav = typeof navigator !== 'undefined' ? navigator.language : 'en'
  return nav?.toLowerCase().startsWith('tr') ? 'tr' : 'en'
}

export const resources = {
  en: { translation: en },
  tr: { translation: tr },
} as const

void i18n.use(initReactI18next).init({
  resources,
  lng: detectLanguage(),
  fallbackLng: 'en',
  supportedLngs: [...LANGUAGES],
  interpolation: { escapeValue: false }, // React already escapes
  returnNull: false,
})

function syncDocument(lng: string) {
  if (typeof document === 'undefined') return
  document.documentElement.lang = lng
  document.title = i18n.t('app.documentTitle')
}

syncDocument(i18n.language)
i18n.on('languageChanged', syncDocument)

/** Changes and persists the UI language. */
export function setLanguage(lng: Language): void {
  try {
    localStorage.setItem(LANGUAGE_STORAGE_KEY, lng)
  } catch {
    /* ignore */
  }
  void i18n.changeLanguage(lng)
}

export function currentLanguage(): Language {
  return isLanguage(i18n.language) ? i18n.language : 'en'
}

export default i18n
