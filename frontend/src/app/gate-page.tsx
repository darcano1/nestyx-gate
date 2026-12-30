import { useEffect, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Logo } from '@/components/logo'
import { changeLanguage, LANGUAGES } from '@/i18n'

/** Frame of the pages in front of the gate: sign in and first-run setup. */
export function GatePage({ title, description, children }: { title: string; description?: ReactNode; children: ReactNode }) {
  const { t, i18n } = useTranslation()
  useEffect(() => {
    document.title = `${title} – Nestyx Gate`
  }, [title])
  return (
    <div className="flex min-h-dvh flex-col bg-chrome">
      <main className="mx-auto w-full max-w-[25rem] flex-1 px-5 pt-[max(2rem,14vh)] pb-8">
        <Logo />
        <h1 className="mt-10 text-xl">{title}</h1>
        {description && <p className="mt-1.5 text-ink-2">{description}</p>}
        <div className="mt-6">{children}</div>
      </main>
      <footer className="mx-auto flex w-full max-w-[25rem] gap-4 px-5 pb-6">
        <span className="sr-only">{t('nav.language')}</span>
        {LANGUAGES.map(({ value, label }) => (
          <button
            key={value}
            type="button"
            lang={value}
            aria-pressed={i18n.language === value}
            onClick={() => void changeLanguage(value)}
            className="min-h-6 text-ink-3 hover:text-ink aria-pressed:font-medium aria-pressed:text-ink"
          >
            {label}
          </button>
        ))}
      </footer>
    </div>
  )
}
