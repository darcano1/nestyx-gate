import { ChevronDown, CircleUser } from 'lucide-react'
import type { ComponentProps } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/button'
import { useMe } from './session'

/** Opens the account menu; stands in its place alone while the menu is loading. */
export function UserButton(props: ComponentProps<'button'>) {
  const { t } = useTranslation()
  const me = useMe()
  return (
    <Button {...props} variant="quiet" aria-label={t('nav.account', { name: me.username })} className="px-2">
      <CircleUser className="size-4" aria-hidden />
      <span className="max-w-32 truncate max-lg:hidden">{me.username}</span>
      <ChevronDown className="size-3.5 max-lg:hidden" aria-hidden />
    </Button>
  )
}
