import { useTranslation } from 'react-i18next'
import { Mark } from '@/components/logo'

export function SplashScreen() {
  const { t } = useTranslation()
  return (
    <div role="status" className="flex min-h-dvh items-center justify-center text-ink-3">
      <Mark className="size-8" />
      <span className="sr-only">{t('common.loading')}</span>
    </div>
  )
}
