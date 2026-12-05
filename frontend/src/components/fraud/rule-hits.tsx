/** Fraud rule hits with bilingual descriptions. / İki dilli açıklamalarla kural eşleşmeleri. */
import { useTranslation } from 'react-i18next'
import type { FraudExplanation, RuleHit } from '@/api/types'
import { JsonViewer } from '@/components/common/json-viewer'
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible'
import { Progress } from '@/components/ui/progress'

export function RuleHits({ hits }: { hits: RuleHit[] }) {
  const { t, i18n } = useTranslation()
  const tr = i18n.language.startsWith('tr')
  if (hits.length === 0) return <p className="text-sm text-muted-foreground">{t('fraud.noRuleHits')}</p>
  const max = Math.max(100, ...hits.map((h) => h.score))
  return (
    <ul className="space-y-3">
      {[...hits]
        .sort((a, b) => b.score - a.score)
        .map((h) => (
          <li key={h.rule} className="rounded-md border p-3">
            <div className="flex items-center justify-between gap-3">
              <span className="font-mono text-xs font-semibold">{t(`fraud.rules.${h.rule}`, { defaultValue: h.rule })}</span>
              <span className="text-sm font-semibold tabular">+{h.score}</span>
            </div>
            <Progress value={(h.score / max) * 100} className="mt-2 h-1.5" aria-label={t('fraud.ruleScore', { score: h.score })} />
            <p className="mt-2 text-sm">{tr ? h.description_tr || h.description : h.description || h.description_tr}</p>
            <p className="mt-0.5 text-xs text-muted-foreground" lang={tr ? 'en' : 'tr'}>
              {tr ? h.description : h.description_tr}
            </p>
            {h.details && Object.keys(h.details).length > 0 ? (
              <Collapsible>
                <CollapsibleTrigger className="mt-2 text-xs text-primary hover:underline">{t('common.details')}</CollapsibleTrigger>
                <CollapsibleContent className="mt-2">
                  <JsonViewer value={h.details} />
                </CollapsibleContent>
              </Collapsible>
            ) : null}
          </li>
        ))}
    </ul>
  )
}

export function ExplanationBlock({ explanation }: { explanation: FraudExplanation | null }) {
  const { t, i18n } = useTranslation()
  if (!explanation) return <p className="text-sm text-muted-foreground">{t('fraud.noExplanation')}</p>
  const tr = i18n.language.startsWith('tr')
  return (
    <div className="space-y-2 text-sm">
      <p>{tr ? explanation.summary_tr || explanation.summary : explanation.summary || explanation.summary_tr}</p>
      {explanation.top_factors.length > 0 ? (
        <div>
          <p className="text-xs font-medium text-muted-foreground">{t('fraud.topFactors')}</p>
          <ul className="mt-1 list-inside list-disc text-sm">
            {explanation.top_factors.map((f) => (
              <li key={f}>{t(`fraud.rules.${f}`, { defaultValue: f })}</li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  )
}
