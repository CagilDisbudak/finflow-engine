/**
 * FinFlow API types – mirror of docs/api.md.
 * FinFlow API tipleri – docs/api.md sözleşmesinin birebir karşılığı.
 *
 * Monetary amounts are always decimal strings (never JS numbers).
 * Tutarlar her zaman ondalık metindir (asla JS sayısı değildir).
 */

/** Decimal amount as a string, e.g. "200.00". */
export type Money = string
/** ISO-8601 UTC timestamp. */
export type IsoDate = string
export type Uuid = string

export const ROLES = ['CUSTOMER', 'OPERATOR', 'FRAUD_ANALYST', 'AUDITOR', 'ADMIN'] as const
export type Role = (typeof ROLES)[number]
export const STAFF_ROLES: readonly Role[] = ['OPERATOR', 'FRAUD_ANALYST', 'AUDITOR', 'ADMIN']

export const LANGUAGES = ['en', 'tr'] as const
export type Language = (typeof LANGUAGES)[number]

export const CURRENCIES = ['USD', 'EUR', 'GBP', 'TRY'] as const
export type Currency = (typeof CURRENCIES)[number]

export interface Paginated<T> {
  items: T[]
  page: number
  page_size: number
  total: number
  total_pages: number
}

/** Some list endpoints document only `{items}`; pagination fields are then optional. */
export interface ItemsResponse<T> {
  items: T[]
  page?: number
  page_size?: number
  total?: number
  total_pages?: number
}

export type QueryValue = string | number | boolean | null | undefined
export type QueryParams = Record<string, QueryValue>

export interface PageParams {
  page?: number
  page_size?: number
}

export interface CommonFilters extends PageParams {
  search?: string
  date_from?: string
  date_to?: string
  ordering?: string
}

/* ------------------------------------------------------------------ identity */

export interface Profile {
  date_of_birth: string | null
  address_line: string | null
  city: string | null
  country: string | null
  kyc_status: string
}

export interface User {
  id: Uuid
  email: string
  first_name: string
  last_name: string
  role: Role
  preferred_language: Language
  created_at: IsoDate
  phone?: string | null
  is_active?: boolean
  profile?: Profile
}

export interface Tokens {
  access: string
  refresh: string
  token_type: 'Bearer'
  expires_in: number
}

export interface AuthResponse {
  user: User
  tokens: Tokens
}

export interface RegisterRequest {
  email: string
  password: string
  first_name: string
  last_name: string
  phone?: string
  preferred_language: Language
}

export interface LoginRequest {
  email: string
  password: string
}

export interface UserUpdateRequest {
  role?: Role
  is_active?: boolean
}

export interface CreateStaffUserRequest {
  email: string
  password: string
  first_name: string
  last_name: string
  role: Role
}

export interface UserFilters extends CommonFilters {
  role?: Role
}

export type AuditOutcome = 'SUCCESS' | 'FAILURE' | 'DENIED' | string

export interface AuditLog {
  id: Uuid
  occurred_at: IsoDate
  service: string
  actor_id: string | null
  actor_role: Role | string | null
  action: string
  resource_type: string | null
  resource_id: string | null
  outcome: AuditOutcome
  ip: string | null
  correlation_id: string | null
  details: Record<string, unknown>
}

export interface AuditLogFilters extends CommonFilters {
  service?: string
  actor_id?: string
  action?: string
  resource_type?: string
  resource_id?: string
  outcome?: string
  correlation_id?: string
}

export interface AdminSetting {
  key: string
  value: unknown
  description: string
  updated_at: IsoDate | null
  updated_by: string | null
}

/* ------------------------------------------------------------------ accounts */

export const ACCOUNT_TYPES = ['CHECKING', 'SAVINGS', 'WALLET'] as const
export type AccountType = (typeof ACCOUNT_TYPES)[number]
export const ACCOUNT_STATUSES = ['ACTIVE', 'FROZEN', 'CLOSED'] as const
export type AccountStatus = (typeof ACCOUNT_STATUSES)[number]

export interface Account {
  id: Uuid
  customer_id: Uuid
  account_number: string
  account_type: AccountType
  currency: Currency
  available_balance: Money
  reserved_balance: Money
  overdraft_limit: Money
  status: AccountStatus
  nickname: string | null
  /** Legal entity of the group that keeps the books (ADR-0015). / Defteri tutan grup şirketi. */
  tenant?: string
  created_at: IsoDate
  updated_at: IsoDate
  closed_at: IsoDate | null
}

export interface AccountFilters extends CommonFilters {
  customer_id?: string
  account_type?: AccountType | ''
  currency?: Currency | ''
  status?: AccountStatus | ''
}

export interface CreateAccountRequest {
  account_type: AccountType
  currency: Currency
  nickname?: string
  tenant?: string
}

export interface AccountBalance {
  account_id: Uuid
  currency: Currency
  available_balance: Money
  reserved_balance: Money
  total_balance: Money
  as_of: IsoDate
}

export const MOVEMENT_TYPES = ['RESERVE', 'RELEASE', 'CAPTURE_DEBIT', 'CAPTURE_CREDIT', 'CREDIT'] as const
export type MovementType = (typeof MOVEMENT_TYPES)[number]

export interface BalanceMovement {
  id: number | string
  account_id: Uuid
  payment_id: Uuid | null
  operation_id: string | null
  movement_type: MovementType
  available_delta: Money
  reserved_delta: Money
  available_after: Money
  reserved_after: Money
  created_at: IsoDate
}

export interface AccountLookup {
  account_id: Uuid
  account_type: AccountType
  currency: Currency
  holder_initials: string
  status: AccountStatus
}

export interface ReasonRequest {
  reason: string
}

/* ------------------------------------------------------------------ payments */

export const PAYMENT_TYPES = ['TRANSFER', 'WALLET_TRANSFER', 'DEPOSIT', 'WITHDRAWAL', 'REFUND'] as const
export type PaymentType = (typeof PAYMENT_TYPES)[number]

export const PAYMENT_STATUSES = [
  'CREATED',
  'VALIDATING',
  'FRAUD_CHECK',
  'FUNDS_RESERVED',
  'PROCESSING',
  'COMPLETED',
  'FAILED',
  'CANCELLED',
  'REVERSING',
  'REVERSED',
] as const
export type PaymentStatus = (typeof PAYMENT_STATUSES)[number]

export interface StatusHistoryEntry {
  from_status: PaymentStatus | null
  to_status: PaymentStatus
  reason_code: string | null
  reason: string | null
  actor: string | null
  saga_step: string | null
  created_at: IsoDate
}

export interface Payment {
  id: Uuid
  payment_type: PaymentType
  status: PaymentStatus
  initiator_id: Uuid
  source_account_id: Uuid | null
  destination_account_id: Uuid | null
  amount: Money
  currency: Currency
  description: string | null
  scheduled_for: IsoDate | null
  original_payment_id: Uuid | null
  refunded_amount: Money
  cancellation_requested: boolean
  ledger_reference: string | null
  failure_code: string | null
  failure_reason: string | null
  created_at: IsoDate
  updated_at: IsoDate
  completed_at: IsoDate | null
  status_history?: StatusHistoryEntry[]
  /** Cross-currency transfers only. / Yalnızca dövizli transferler. */
  destination_amount?: Money | null
  destination_currency?: Currency | null
  fx_rate?: string | null
  fx_mid_rate?: string | null
  fx_quote_id?: Uuid | null
}

export interface PaymentFilters extends CommonFilters {
  status?: PaymentStatus | ''
  payment_type?: PaymentType | ''
  account_id?: string
}

export interface TransferRequest {
  source_account_id: Uuid
  destination_account_id?: Uuid
  destination_account_number?: string
  amount: Money
  currency: Currency
  description: string
  scheduled_for: IsoDate | null
  /** Required when the destination account has another currency. / Hedef başka para birimindeyse zorunlu. */
  fx_quote_id?: Uuid
}

/** POST /payments/fx/quotes – a single-use, short-lived price. / Tek kullanımlık, kısa ömürlü teklif. */
export interface FxQuote {
  id: Uuid
  source_currency: Currency
  destination_currency: Currency
  source_amount: Money
  destination_amount: Money
  rate: string
  mid_rate: string
  spread_bps: number
  fx_revenue: Money
  expires_at: IsoDate
  created_at: IsoDate
}

export interface FxRates {
  base_currency: Currency
  spread_bps: number
  rates: Record<string, string>
  updated_at: IsoDate | null
}

export interface FxPosition {
  balance: Money
  base_value: Money
}

export interface FxPositions {
  base_currency: Currency
  rates: Record<string, string>
  positions: Record<string, FxPosition>
  net_position_base: Money
  booked_revaluation: Money
  unbooked_delta: Money
}

export interface FxRevaluationRun {
  id: Uuid
  reference: string
  run_at: IsoDate
  rates: Record<string, string>
  positions: Record<string, FxPosition>
  net_position_base: Money
  previously_booked: Money
  delta: Money
  entry_id: Uuid | null
  triggered_by: string
  base_currency: Currency
}

export interface CashOperationRequest {
  account_id: Uuid
  amount: Money
  currency: Currency
  description: string
}

export interface RefundRequest {
  amount: Money
  reason: string
}

/* ------------------------------------------------------------------ sagas */

export const SAGA_STATUSES = [
  'RUNNING',
  'AWAITING_REVIEW',
  'COMPENSATING',
  'COMPLETED',
  'FAILED',
  'CANCELLED',
  'STUCK',
] as const
export type SagaStatus = (typeof SAGA_STATUSES)[number]
export type SagaType = 'TRANSFER' | 'WALLET_TRANSFER' | 'REFUND' | 'WITHDRAWAL' | 'DEPOSIT' | 'REVERSAL'
export type SagaStepStatus = 'STARTED' | 'SUCCEEDED' | 'FAILED' | 'COMPENSATED' | 'RETRIED' | 'IGNORED'

export interface SagaStep {
  step: string
  service: string
  status: SagaStepStatus
  command_id: string | null
  reply_event_id: string | null
  details: Record<string, unknown>
  started_at: IsoDate | null
  finished_at: IsoDate | null
}

export interface Saga {
  id: Uuid
  payment_id: Uuid
  saga_type: SagaType
  status: SagaStatus
  current_step: string | null
  attempts: number
  failure_code: string | null
  failure_reason: string | null
  created_at: IsoDate
  updated_at: IsoDate
  completed_at: IsoDate | null
  steps?: SagaStep[]
}

export interface SagaFilters extends PageParams {
  status?: SagaStatus | ''
  saga_type?: SagaType | ''
  payment_id?: string
}

export interface SagaStats {
  active: number
  by_status: Partial<Record<SagaStatus, number>>
  by_type: Record<string, number>
}

/* ------------------------------------------------------------------ ledger */

export type EntryType = 'TRANSFER' | 'DEPOSIT' | 'WITHDRAWAL' | 'REFUND' | 'REVERSAL'
export const ENTRY_TYPES: readonly EntryType[] = ['TRANSFER', 'DEPOSIT', 'WITHDRAWAL', 'REFUND', 'REVERSAL']
export type Direction = 'DEBIT' | 'CREDIT'

export interface LedgerLine {
  line_no: number
  account_ref: string
  ledger_account_id: Uuid
  direction: Direction
  amount: Money
  /** Per-line currency (cross-currency entries). / Satır para birimi. */
  currency?: Currency
}

export interface LedgerEntry {
  id: Uuid
  reference: string
  entry_type: EntryType
  payment_id: Uuid | null
  currency: Currency
  description: string | null
  reverses_entry_id: Uuid | null
  reversed_by_entry_id: Uuid | null
  correlation_id: string | null
  posted_at: IsoDate
  lines: LedgerLine[]
  /** Ledger shard holding this part of the entry (ADR-0015). / Kaydın bu parçasını tutan defter parçası. */
  shard?: number
}

export interface LedgerEntryFilters extends CommonFilters {
  account_id?: string
  payment_id?: string
  reference?: string
  entry_type?: EntryType | ''
  currency?: Currency | ''
}

export interface LedgerAccount {
  id?: Uuid
  account_ref: string
  account_class: 'LIABILITY' | 'ASSET'
  normal_side: Direction
  currency: Currency
  balance: Money
  allow_negative: boolean
  customer_id?: Uuid | null
}

export interface LedgerAccountBalance {
  account_ref: string
  currency: Currency
  balance: Money
  total_debits: Money
  total_credits: Money
  entry_count: number
}

export interface TrialBalanceCurrency {
  currency: Currency
  total_debits: Money
  total_credits: Money
  difference: Money
  balanced: boolean
}

export interface ShardTrialBalance {
  shard: number
  balanced: boolean
  entry_count: number
}

export interface IntershardClearing {
  shard: number
  peer: number
  currency: Currency
  balance: Money
  peer_balance: Money
  mirrored: boolean
}

export interface TrialBalance {
  currencies: TrialBalanceCurrency[]
  all_balanced: boolean
  entry_count: number
  generated_at: IsoDate
  shards?: ShardTrialBalance[]
  intershard?: IntershardClearing[]
}

/* ------------------------------------------------------------------ fraud */

export const RISK_LEVELS = ['LOW', 'MEDIUM', 'HIGH', 'CRITICAL'] as const
export type RiskLevel = (typeof RISK_LEVELS)[number]
export type FraudDecision = 'APPROVE' | 'REVIEW' | 'REJECT'
export const ALERT_STATUSES = ['OPEN', 'APPROVED', 'REJECTED', 'AUTO_APPROVED', 'AUTO_REJECTED'] as const
export type AlertStatus = (typeof ALERT_STATUSES)[number]

export interface RuleHit {
  rule: string
  score: number
  description: string
  description_tr: string
  details: Record<string, unknown>
}

export interface FraudExplanation {
  summary: string
  summary_tr: string
  top_factors: string[]
}

export interface FraudAlert {
  id: Uuid
  payment_id: Uuid
  risk_level: RiskLevel
  risk_score: number
  decision: FraudDecision
  status: AlertStatus
  customer_id: Uuid
  amount: Money
  currency: Currency
  anomaly_score: number | null
  model_version: string | null
  rule_hits: RuleHit[]
  explanation: FraudExplanation | null
  llm_explanation: string | null
  reviewer_id: Uuid | null
  review_notes: string | null
  reviewed_at: IsoDate | null
  created_at: IsoDate
}

export interface FraudAlertFilters extends CommonFilters {
  status?: AlertStatus | ''
  risk_level?: RiskLevel | ''
}

export interface FraudReviewRequest {
  decision: 'APPROVE' | 'REJECT'
  notes: string
}

/** Assessment shape is not fully specified; fields mirror the fraud_assessments table. */
export interface FraudAssessment {
  payment_id: Uuid
  score?: number
  risk_score?: number
  risk_level: RiskLevel
  decision: FraudDecision
  rule_hits: RuleHit[]
  anomaly_score: number | null
  model_version: string | null
  explanation: FraudExplanation | null
  llm_explanation: string | null
  created_at?: IsoDate
}

export interface FraudStats {
  risk_distribution: Partial<Record<RiskLevel, number>>
  decisions: Record<string, number>
  open_alerts: number
  model: { version: string; trained_at: IsoDate | null; educational: boolean }
}

export interface FraudSettings {
  medium_threshold: number
  high_threshold: number
  critical_threshold: number
  large_amount: Money
  velocity_window_minutes: number
  velocity_max_count: number
  llm_enabled: boolean
}

/* ------------------------------------------------------------------ notifications */

export interface AppNotification {
  id: Uuid
  template: string
  subject: string
  body: string
  subject_tr: string
  body_tr: string
  channel: string
  status: string
  payment_id: Uuid | null
  read_at: IsoDate | null
  created_at: IsoDate
}

/* ------------------------------------------------------------------ reporting */

export interface CurrencyAmount {
  currency: Currency
  amount: Money
}

export interface DashboardMetrics {
  window: string
  scope: 'global' | 'customer'
  total_volume: CurrencyAmount[]
  successful_transactions: number
  failed_transactions: number
  pending_transactions: number
  success_rate: number | null
  avg_processing_latency_ms: number | null
  transactions_per_second: number | null
  flagged_transactions: number
  risk_distribution: Partial<Record<RiskLevel, number>>
  kafka_consumer_lag: number | null
  active_sagas: number | null
  generated_at: IsoDate
}

export interface TimeseriesPoint {
  bucket_start: IsoDate
  /** Not typed precisely in docs/api.md: a decimal string (money) or a count. */
  volume: Money | number
  completed: number
  failed: number
  pending: number
}

export interface KafkaLagItem {
  group: string
  topic: string
  lag: number
  partitions: number
}

export interface KafkaLag {
  items: KafkaLagItem[]
  total_lag: number
}

export type CheckStatus = 'PASS' | 'FAIL' | 'ERROR'

export interface ReconciliationCheck {
  status: CheckStatus
  details: Record<string, unknown>
}

export const RECON_CHECKS = [
  'trial_balance',
  'account_vs_ledger',
  'pending_payments',
  'stuck_sagas',
  'outbox_backlog',
  'expired_reservations',
  'completed_without_ledger',
  'event_sourced_balances',
] as const

export type DiscrepancyStatus = 'OPEN' | 'ACKNOWLEDGED' | 'RESOLVED'

export interface Discrepancy {
  id: Uuid
  report_id: Uuid
  check: string
  severity: RiskLevel
  resource_type: string | null
  resource_id: string | null
  expected: unknown
  actual: unknown
  message: string
  status: DiscrepancyStatus
  reviewer_id: Uuid | null
  notes: string | null
  created_at: IsoDate
  reviewed_at: IsoDate | null
}

export interface ReconciliationReport {
  id: Uuid
  status: string
  started_at: IsoDate
  finished_at: IsoDate | null
  discrepancy_count: number
  checks: Record<string, ReconciliationCheck>
  discrepancies?: Discrepancy[]
}

export interface DiscrepancyReviewRequest {
  status: 'ACKNOWLEDGED' | 'RESOLVED'
  notes: string
}

export interface EventRecord {
  event_id: Uuid
  event_type: string
  topic: string
  partition?: number | null
  offset?: number | null
  key: string | null
  correlation_id: string | null
  causation_id?: string | null
  producer: string
  occurred_at: IsoDate
  schema_version?: number
  payload?: Record<string, unknown>
  headers?: Record<string, unknown>
}

export interface EventFilters extends CommonFilters {
  topic?: string
  event_type?: string
  correlation_id?: string
  key?: string
  producer?: string
}

export interface EventTopic {
  topic: string
  count: number
  last_event_at: IsoDate | null
}

export type ReportFormat = 'csv' | 'pdf'

export interface DailySummaryItem {
  date: string
  currency: Currency
  payment_count: number
  completed_count: number
  failed_count: number
  volume: Money
  avg_latency_ms: number | null
}

export interface StatementLine {
  posted_at: IsoDate
  reference: string
  description: string | null
  direction: Direction
  amount: Money
  balance_after: Money
}

/** Event-sourced account state (reporting, ADR-0010). / Olay kaynaklı hesap durumu. */
export interface AccountStreamState {
  account_id: Uuid
  as_of: IsoDate | null
  currency: string | null
  status: string | null
  balance: Money
  available: Money
  reserved: Money
  version: number
  snapshot_seq: number
  events_replayed: number
  opened_at: IsoDate | null
  last_event_at: IsoDate | null
}

export type AccountStreamKind = 'OPENED' | 'STATUS' | 'RESERVED' | 'RELEASED' | 'DEBITED' | 'CREDITED' | 'ADJUSTED'

export interface AccountStreamEvent {
  seq: number
  kind: AccountStreamKind
  amount: Money
  currency: string | null
  status: string | null
  reason?: string | null
  source_event_type: string
  source_event_id: Uuid
  payment_id: Uuid | null
  occurred_at: IsoDate
}

export interface Statement {
  account_id: Uuid
  currency: Currency
  opening_balance: Money
  closing_balance: Money
  total_debits: Money
  total_credits: Money
  lines: StatementLine[]
}

/* ------------------------------------------------------------------ gateway */

export interface ServiceHealth {
  name: string
  url: string
  status: string
  latency_ms: number | null
  checks: Record<string, unknown>
  circuit: 'CLOSED' | 'OPEN' | 'HALF_OPEN' | string
}

export interface SystemHealth {
  status: 'ok' | 'degraded' | string
  services: ServiceHealth[]
  infrastructure: Record<string, string>
}

export interface OutboxStats {
  service: string
  pending: number
  failed: number
  published: number
  oldest_pending_age_seconds: number | null
}

export interface SystemInfo {
  name: string
  version: string
  environment: string
  educational_simulation: boolean
  chaos_enabled: boolean
}

export interface SimulationScenario {
  id: string
  name: string
  name_tr: string
  description: string
  description_tr: string
}

export interface ActiveFault {
  service: string
  fault: string
  value: string
  ttl_seconds: number | null
}

export interface SimulationsOverview {
  scenarios: SimulationScenario[]
  active_faults: ActiveFault[]
  /** Shape not specified: interpreted as service → faults[] or fault → description. */
  known_faults: Record<string, unknown>
}

export interface SetFaultRequest {
  service: string
  fault: string
  value: string
  ttl_seconds: number
}

export type SimulationRunStatus = 'RUNNING' | 'PASSED' | 'FAILED'

export interface SimulationStep {
  at: IsoDate
  message: string
  message_tr: string
  status: string
  data: unknown
}

export interface SimulationRun {
  run_id: string
  scenario_id: string
  status: SimulationRunStatus
  started_at: IsoDate
  finished_at: IsoDate | null
  steps: SimulationStep[]
  verification: Record<string, unknown>
}
