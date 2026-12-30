import { useTranslation } from 'react-i18next'
import { Route, Routes } from 'react-router'
import { useCan } from '@/app/session'
import { AccountsSettings } from '@/components/settings-accounts'
import { GeneralSettings } from '@/components/settings-general'
import { ConnectionSettings, OwnAccountSettings } from '@/components/settings-other'
import { PageHeader } from '@/components/ui/page'
import { LinkTabs } from '@/components/ui/tabs'

export default function SettingsPage() {
  const { t } = useTranslation()
  const isAdmin = useCan('admin')
  return (
    <>
      <PageHeader title={t('nav.settings')} />
      <LinkTabs
        label={t('nav.settings')}
        tabs={[
          { to: '/settings', label: t('settings.general'), end: true },
          ...(isAdmin ? [{ to: '/settings/accounts', label: t('settings.accounts') }] : []),
          { to: '/settings/account', label: t('settings.account') },
          { to: '/settings/connection', label: t('settings.connection') },
        ]}
      />
      <div className="pt-2">
        <Routes>
          <Route index element={<GeneralSettings />} />
          <Route path="accounts" element={<AccountsSettings />} />
          <Route path="account" element={<OwnAccountSettings />} />
          <Route path="connection" element={<ConnectionSettings />} />
        </Routes>
      </div>
    </>
  )
}
