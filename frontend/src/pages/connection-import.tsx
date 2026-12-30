import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { useCan } from '@/app/session'
import { Button } from '@/components/ui/button'
import { Notice } from '@/components/ui/notice'
import { PageHeader } from '@/components/ui/page'
import { toast } from '@/components/ui/toast'
import { VpnImport } from '@/components/vpn-import'

export default function ConnectionImportPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const canEdit = useCan('admin')
  return (
    <>
      <PageHeader
        title={t('vpn.import.title')}
        description={t('vpn.import.description')}
        back={{ to: '/connections', label: t('nav.connections') }}
      />
      {canEdit ? (
        <VpnImport
          onSaved={(vpn) => {
            toast.success(t('vpn.import.done', { name: vpn.name }))
            void navigate(`/connections/${vpn.id}`)
          }}
          secondary={
            <Button variant="quiet" asChild>
              <Link to="/connections">{t('common.cancel')}</Link>
            </Button>
          }
        />
      ) : (
        <Notice tone="warn">{t('common.adminOnly')}</Notice>
      )}
    </>
  )
}
