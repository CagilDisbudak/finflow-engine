/** Wallets: WALLET accounts + wallet-to-wallet transfer. / Cüzdanlar ve cüzdandan cüzdana transfer. */
import { useQuery } from '@tanstack/react-query'
import { Wallet } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { accountsApi } from '@/api/services/accounts'
import { CreateAccountDialog } from '@/components/accounts/create-account-dialog'
import { MoneyText } from '@/components/common/money'
import { PageHeader } from '@/components/common/page-header'
import { CardsSkeleton, EmptyState, QueryState } from '@/components/common/states'
import { StatusBadge } from '@/components/common/status-badge'
import { TransferForm } from '@/components/transfer/transfer-form'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'

export default function WalletsPage() {
  const { t } = useTranslation()
  const filters = { account_type: 'WALLET' as const, page_size: 100 }
  const wallets = useQuery({ queryKey: ['accounts', 'list', filters], queryFn: () => accountsApi.list(filters) })
  return (
    <div className="space-y-6">
      <PageHeader icon={<Wallet />} title={t('wallets.title')} description={t('wallets.subtitle')} actions={<CreateAccountDialog fixedType="WALLET" triggerLabel={t('wallets.create')} />} />
      <QueryState
        query={wallets}
        loading={<CardsSkeleton count={3} />}
        isEmpty={(d) => d.items.length === 0}
        empty={<EmptyState icon={<Wallet />} title={t('wallets.empty')} description={t('wallets.emptyHint')} action={<CreateAccountDialog fixedType="WALLET" triggerLabel={t('wallets.create')} />} />}
      >
        {(d) => (
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
            {d.items.map((w) => (
              <Link key={w.id} to={`/accounts/${w.id}`} className="group rounded-xl focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none">
                <Card className="relative overflow-hidden border-0 bg-gradient-to-br from-blue-700 to-indigo-800 text-white transition-shadow group-hover:shadow-lg">
                  <CardContent className="space-y-6 px-5">
                    <div className="flex items-center justify-between">
                      <span className="text-sm font-medium opacity-90">{w.nickname || t('accountType.WALLET')}</span>
                      <StatusBadge kind="account" value={w.status} className="border-white/30 bg-white/15 text-white dark:bg-white/15 dark:text-white" dot={false} />
                    </div>
                    <div>
                      <p className="text-xs opacity-75">{t('accounts.available')}</p>
                      <MoneyText amount={w.available_balance} currency={w.currency} className="text-2xl font-semibold" />
                      {w.reserved_balance && w.reserved_balance !== '0.00' ? (
                        <p className="text-xs opacity-75">
                          {t('accounts.reserved')}: <MoneyText amount={w.reserved_balance} currency={w.currency} />
                        </p>
                      ) : null}
                    </div>
                    <p className="font-mono text-xs tracking-wider opacity-80">{w.account_number}</p>
                  </CardContent>
                </Card>
              </Link>
            ))}
          </div>
        )}
      </QueryState>
      <Card>
        <CardHeader>
          <CardTitle>{t('wallets.transferTitle')}</CardTitle>
          <CardDescription>{t('wallets.transferHint')}</CardDescription>
        </CardHeader>
        <CardContent>
          <TransferForm walletOnly />
        </CardContent>
      </Card>
    </div>
  )
}
