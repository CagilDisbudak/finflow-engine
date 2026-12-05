import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import type { Account } from '@/api/types'
import { IdText } from '@/components/common/copy-button'
import { MoneyText } from '@/components/common/money'
import { StatusBadge } from '@/components/common/status-badge'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { formatDate } from '@/lib/format'

export function AccountsTable({ accounts, showCustomer }: { accounts: Account[]; showCustomer?: boolean }) {
  const { t, i18n } = useTranslation()
  const navigate = useNavigate()
  return (
    <div className="overflow-x-auto">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>{t('accounts.account')}</TableHead>
            <TableHead>{t('accounts.number')}</TableHead>
            {showCustomer ? <TableHead>{t('accounts.customer')}</TableHead> : null}
            <TableHead>{t('common.currency')}</TableHead>
            <TableHead className="text-right">{t('accounts.available')}</TableHead>
            <TableHead className="text-right">{t('accounts.reserved')}</TableHead>
            <TableHead>{t('common.status')}</TableHead>
            <TableHead>{t('common.createdAt')}</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {accounts.map((a) => (
            <TableRow
              key={a.id}
              className="cursor-pointer"
              onClick={(e) => {
                if ((e.target as HTMLElement).closest('a,button')) return
                void navigate(`/accounts/${a.id}`)
              }}
            >
              <TableCell>
                <Link to={`/accounts/${a.id}`} className="font-medium hover:underline">
                  {a.nickname || t(`accountType.${a.account_type}`)}
                </Link>
                <span className="block text-xs text-muted-foreground">{t(`accountType.${a.account_type}`)}</span>
              </TableCell>
              <TableCell className="font-mono text-xs whitespace-nowrap">{a.account_number}</TableCell>
              {showCustomer ? (
                <TableCell>
                  <IdText value={a.customer_id} />
                </TableCell>
              ) : null}
              <TableCell>{a.currency}</TableCell>
              <TableCell className="text-right font-medium">
                <MoneyText amount={a.available_balance} currency={a.currency} />
              </TableCell>
              <TableCell className="text-right text-muted-foreground">
                <MoneyText amount={a.reserved_balance} currency={a.currency} />
              </TableCell>
              <TableCell>
                <StatusBadge kind="account" value={a.status} />
              </TableCell>
              <TableCell className="text-xs tabular">{formatDate(a.created_at, i18n.language)}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  )
}
