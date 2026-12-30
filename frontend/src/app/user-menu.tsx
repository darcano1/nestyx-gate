import { LogOut } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Dropdown, DropdownChoice, DropdownItem, DropdownLabel, DropdownSeparator } from '@/components/ui/menu'
import { changeLanguage, LANGUAGES, type Language } from '@/i18n'
import { useMe, useSignOut } from './session'
import { setTheme, useTheme } from './theme'
import { UserButton } from './user-button'

/** Account, appearance and language. Loaded after the shell: the menu library is 20 kB. */
export default function UserMenu({ defaultOpen }: { defaultOpen?: boolean }) {
  const { t, i18n } = useTranslation()
  const me = useMe()
  const theme = useTheme()
  const signOut = useSignOut()
  return (
    <Dropdown
      defaultOpen={defaultOpen}
      trigger={
        <UserButton />
      }
    >
      <DropdownLabel>
        {me.username}, {t(`role.${me.role}`)}
      </DropdownLabel>
      <DropdownSeparator />
      <DropdownChoice
        label={t('theme.label')}
        value={theme}
        onChange={setTheme}
        options={(['system', 'light', 'dark'] as const).map((value) => ({ value, label: t(`theme.${value}`) }))}
      />
      <DropdownSeparator />
      <DropdownChoice<Language>
        label={t('nav.language')}
        value={i18n.language as Language}
        onChange={(language) => void changeLanguage(language)}
        options={LANGUAGES}
      />
      <DropdownSeparator />
      <DropdownItem icon={<LogOut className="size-4" aria-hidden />} onSelect={() => signOut.start(undefined)}>
        {t('session.signOut')}
      </DropdownItem>
    </Dropdown>
  )
}
