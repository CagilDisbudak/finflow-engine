/** Money transfer page: transfer / deposit / withdrawal tabs. / Para transferi sayfası. */
import { ArrowLeftRight } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { useSearchParams } from 'react-router'
import { PageHeader } from '@/components/common/page-header'
import { CashForm } from '@/components/transfer/cash-form'
import { TransferForm } from '@/components/transfer/transfer-form'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { can } from '@/lib/permissions'
import { useAuth } from '@/providers/auth-context'

type Tab = 'transfer' | 'deposit' | 'withdrawal'

export default function TransferPage() {
  const { t } = useTranslation()
  const { user } = useAuth()
  const [sp, setSp] = useSearchParams()
  const role = user?.role
  const tabs: Tab[] = [
    ...(can(role, 'createTransfer') ? (['transfer'] as const) : []),
    ...(can(role, 'deposit') ? (['deposit'] as const) : []),
    ...(can(role, 'withdraw') ? (['withdrawal'] as const) : []),
  ]
  const requested = sp.get('tab') as Tab | null
  const tab: Tab = requested && tabs.includes(requested) ? requested : (tabs[0] ?? 'deposit')
  const anyAccount = can(role, 'depositToAnyAccount')

  return (
    <div>
      <PageHeader icon={<ArrowLeftRight />} title={t('transfer.title')} description={t('transfer.subtitle')} />
      <Tabs
        value={tab}
        onValueChange={(v) =>
          setSp(
            (prev) => {
              const next = new URLSearchParams(prev)
              next.set('tab', v)
              return next
            },
            { replace: true },
          )
        }
      >
        <TabsList>
          {tabs.map((tb) => (
            <TabsTrigger key={tb} value={tb}>
              {t(`transfer.tabs.${tb}`)}
            </TabsTrigger>
          ))}
        </TabsList>
        {tabs.includes('transfer') ? (
          <TabsContent value="transfer">
            <Card>
              <CardHeader>
                <CardTitle>{t('transfer.tabs.transfer')}</CardTitle>
                <CardDescription>{t('transfer.transferHint')}</CardDescription>
              </CardHeader>
              <CardContent>
                <TransferForm defaultSourceId={sp.get('source') ?? undefined} />
              </CardContent>
            </Card>
          </TabsContent>
        ) : null}
        {tabs.includes('deposit') ? (
          <TabsContent value="deposit">
            <Card>
              <CardHeader>
                <CardTitle>{t('transfer.tabs.deposit')}</CardTitle>
                <CardDescription>{anyAccount ? t('transfer.depositHintStaff') : t('transfer.depositHint')}</CardDescription>
              </CardHeader>
              <CardContent>
                <CashForm kind="deposit" anyAccount={anyAccount} defaultAccountId={sp.get('account') ?? undefined} />
              </CardContent>
            </Card>
          </TabsContent>
        ) : null}
        {tabs.includes('withdrawal') ? (
          <TabsContent value="withdrawal">
            <Card>
              <CardHeader>
                <CardTitle>{t('transfer.tabs.withdrawal')}</CardTitle>
                <CardDescription>{t('transfer.withdrawalHint')}</CardDescription>
              </CardHeader>
              <CardContent>
                <CashForm kind="withdrawal" defaultAccountId={sp.get('account') ?? undefined} />
              </CardContent>
            </Card>
          </TabsContent>
        ) : null}
      </Tabs>
    </div>
  )
}
