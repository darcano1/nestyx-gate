import i18next from 'i18next'
import { initReactI18next } from 'react-i18next'
import en from './en.json'

declare module 'i18next' {
  interface CustomTypeOptions {
    defaultNS: 'translation'
    resources: { translation: typeof en }
  }
}

export type Language = 'en' | 'it'
export const LANGUAGES: { value: Language; label: string }[] = [
  { value: 'en', label: 'English' },
  { value: 'it', label: 'Italiano' },
]

const STORAGE_KEY = 'nestyx-gate.language'

function preferred(): Language {
  let stored: string | null = null
  try {
    stored = localStorage.getItem(STORAGE_KEY)
  } catch {
    // Storage can be blocked; the browser language decides.
  }
  const wanted = stored ?? navigator.language
  return LANGUAGES.find(({ value }) => wanted.toLowerCase().startsWith(value))?.value ?? 'en'
}

async function activate(language: Language) {
  if (language === 'it' && !i18next.hasResourceBundle('it', 'translation')) {
    const { default: it } = await import('./it.json')
    i18next.addResourceBundle('it', 'translation', it)
  }
  await i18next.changeLanguage(language)
  document.documentElement.lang = language
}

export async function setupLanguage() {
  await i18next.use(initReactI18next).init({
    lng: 'en',
    fallbackLng: 'en',
    resources: { en: { translation: en } },
    interpolation: { escapeValue: false }, // React escapes.
  })
  await activate(preferred())
}

export function changeLanguage(language: Language) {
  try {
    localStorage.setItem(STORAGE_KEY, language)
  } catch {
    // The choice then lasts until the page is reloaded.
  }
  return activate(language)
}
