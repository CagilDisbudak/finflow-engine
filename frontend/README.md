# FinFlow Frontend / FinFlow Arayüzü

> **Educational simulation – no real money.** / **Eğitim amaçlı simülasyon – gerçek para yoktur.**

Enterprise-style banking dashboard for the FinFlow distributed payment simulation.
Vite · React 19 · TypeScript (strict) · Tailwind CSS v4 · shadcn/ui (Radix) · TanStack Query ·
React Router · react-hook-form + zod · react-i18next (EN/TR) · Recharts · lucide-react.

[Türkçe bölüm aşağıdadır](#türkçe)

---

## English

### Scripts

| Script | What it does |
|---|---|
| `npm run dev` | Vite dev server on `:5173`; `/api` and `/.well-known` are proxied to `VITE_PROXY_TARGET` (default `http://localhost:8800`) |
| `npm run build` | `tsc -b` (strict type-check) + `vite build` → `dist/` |
| `npm run preview` | Serve the production build on `:4173` (same proxy rules) |
| `npm run lint` | ESLint (typescript-eslint, react-hooks, react-refresh) |
| `npm run test` | Vitest (jsdom) – unit + component tests |
| `npm run typecheck` | Type-check only |

### Environment

| Variable | Default | Purpose |
|---|---|---|
| `VITE_API_BASE_URL` | `/api/v1` | API base path used by the browser (build time) |
| `VITE_PROXY_TARGET` | `http://localhost:8800` | Dev/preview proxy target for `/api` and `/.well-known` |

See `.env.example`. In Docker, nginx proxies `/api/` and `/.well-known/` to `http://gateway:8800`.

### Docker

`Dockerfile` builds with `node:26-alpine` and serves `dist/` with `nginx:1.29-alpine` as the
unprivileged `nginx` user on port 80 (compose maps `5173:80`). `nginx.conf` provides the SPA
fallback, gzip, security headers (CSP, X-Frame-Options, …), `client_max_body_size 1m`, long-lived
caching for hashed assets and a `/healthz` endpoint.

```bash
docker build -t finflow/frontend:local frontend
docker compose up frontend   # from the repository root
```

### Structure

```
src/
├── api/                 typed client for every endpoint in docs/api.md
│   ├── client.ts        fetch wrapper: base URL, Bearer token, X-Correlation-ID, timeouts,
│   │                    single-flight refresh on 401 TOKEN_EXPIRED + one retry, blob downloads
│   ├── errors.ts        ApiError, standard error-body parsing, code → i18n key, retryability
│   ├── tokens.ts        access token in memory, refresh token in localStorage (trade-off documented)
│   ├── single-flight.ts
│   ├── types.ts         request/response types (amounts are strings)
│   └── services/        identity, accounts, payments, sagas, ledger, fraud, notifications, reporting, system
├── components/
│   ├── ui/              shadcn/ui components (generated with the shadcn CLI, Radix primitives)
│   ├── layout/          app shell, sidebar, header (language, theme, notifications, user menu), banner
│   ├── common/          status badges, money, KPI cards, filters, pagination, JSON viewer, states…
│   ├── charts/          Recharts wrappers with chart/table toggle
│   ├── payments/        lifecycle diagram, saga swim-lanes, idempotency key box, tables
│   └── accounts/ fraud/ ledger/ transfer/
├── hooks/               URL list params, idempotent submit, polling queries, debounce
├── i18n/                react-i18next setup + locales/en.json, locales/tr.json (identical key sets)
├── lib/                 money (BigInt minor units, Intl formatting), permissions (§10.3 matrix),
│                        lifecycle graph, idempotency key manager, formatting, status colours
├── pages/               one folder per area (lazy-loaded routes)
├── providers/           auth + theme providers
└── routes/              router, guards (RequireAuth / RequireRole / GuestOnly), navigation
```

### Pages

| Route | Page | Roles | Endpoints |
|---|---|---|---|
| `/login`, `/register` | Login, registration (password-policy hints) | public | `POST /auth/login`, `/auth/register` |
| `/dashboard` | Customer or staff dashboard: KPIs, charts, accounts, recent payments, notifications, saga stats, Kafka lag, report exports | all | `/dashboard/metrics`, `/dashboard/timeseries`, `/dashboard/kafka-lag`, `/sagas/stats`, `/accounts`, `/payments`, `/notifications`, `/reports/*` |
| `/accounts`, `/accounts/:id` | List, open account, detail (operational vs ledger balance), movements, statement CSV/PDF, freeze/unfreeze/close | all (actions per role) | `/accounts…`, `/ledger/accounts/{ref}/balance`, `/reports/statements` |
| `/wallets` | Wallet cards + wallet-to-wallet transfer | CUSTOMER | `/accounts?account_type=WALLET`, `/accounts/lookup`, `POST /payments/transfers` |
| `/transfer` | Transfer (own account or number with lookup preview, schedule), deposit, withdrawal; shows the Idempotency-Key | CUSTOMER; deposit also OPERATOR/ADMIN | `/accounts`, `/accounts/lookup`, `POST /payments/transfers|deposits|withdrawals` |
| `/transactions` | History with filters, search, date range, ordering, pagination, CSV/PDF export | all | `/payments`, `/reports/transactions` |
| `/payments/:id` | Details, live polling until terminal, cancel / refund / reverse, lifecycle, saga swim-lanes, ledger postings, fraud assessment | all (actions per role) | `/payments/{id}`, `/sagas/{payment_id}`, `/ledger/entries`, `/fraud/assessments/{id}`, `POST …/cancel|refund|reverse` |
| `/lifecycle`, `/payments/:id/lifecycle` | Payment lifecycle visualisation: state diagram with path taken, swim-lanes per service, expected steps, Kafka events | all (events: staff) | `/payments`, `/payments/{id}`, `/sagas/{payment_id}`, `/events?key=` |
| `/ledger` | Ledger explorer: expandable debit/credit lines, filters, ledger accounts, trial balance | all (accounts/trial balance: staff) | `/ledger/entries`, `/ledger/accounts`, `/ledger/trial-balance` |
| `/fraud`, `/fraud/alerts/:id` | Fraud monitoring (stats, risk distribution, alerts) and manual review (rule hits EN/TR, explanation, AI explanation, approve/reject) | OPERATOR, FRAUD_ANALYST, AUDITOR, ADMIN (review: FRAUD_ANALYST, ADMIN) | `/fraud/stats`, `/fraud/alerts`, `POST /fraud/alerts/{id}/explain|review`, `/reports/fraud-alerts` |
| `/reconciliation` | Reports, run now, check results, discrepancies acknowledge/resolve | OPERATOR, AUDITOR, ADMIN (actions: ADMIN) | `/reconciliation/*` |
| `/events` | Kafka event explorer: filters, JSON viewer, correlation flow, DLQ/retry topics | OPERATOR, AUDITOR, ADMIN | `/events`, `/events/{id}`, `/events/topics` |
| `/health` | Service health, circuit breakers, outbox, Kafka lag, stuck sagas (retry: ADMIN), auto-refresh | OPERATOR, AUDITOR, ADMIN | `/system/health`, `/system/outbox`, `/dashboard/kafka-lag`, `/sagas/stats`, `/sagas`, `POST /sagas/{id}/retry` |
| `/audit` | Audit logs with filters and pagination | AUDITOR, ADMIN | `/audit/logs` |
| `/admin/settings` | Users & roles, system settings (JSON), fraud thresholds | ADMIN | `/users`, `/admin/settings`, `/fraud/settings` |
| `/admin/simulations` | Failure simulation: scenarios, run + live step log, verification, active faults set/clear | ADMIN | `/admin/simulations…`, `/system/info` |
| `/notifications` | Notification inbox, mark as read (header bell shows unread badge) | all | `/notifications`, `/notifications/unread-count` |

### Key behaviours

* **Money** – amounts are strings end-to-end, validated with `^\d{1,10}(\.\d{1,2})?$`, compared/summed
  as BigInt minor units and formatted by passing the decimal string to `Intl.NumberFormat`.
* **Idempotency** – every money-moving POST gets a `crypto.randomUUID()` key per submission; after a
  network error/timeout/5xx the same payload is resubmitted with the **same** key (“retrying safely”).
* **Auth** – access token in memory, refresh token in localStorage (see `src/api/tokens.ts`);
  401 `TOKEN_EXPIRED` → one shared refresh → one retry; rejected refresh → logout.
* **Errors** – the standard error body is parsed, `error.code` is translated, and the correlation id is
  shown in toasts/error states (copyable).
* **i18n / theme** – EN/TR switcher and light/dark/system theme, both persisted in localStorage.

---

## Türkçe

### Komutlar

| Komut | Açıklama |
|---|---|
| `npm run dev` | `:5173` üzerinde Vite geliştirme sunucusu; `/api` ve `/.well-known` istekleri `VITE_PROXY_TARGET` adresine (varsayılan `http://localhost:8800`) yönlendirilir |
| `npm run build` | `tsc -b` (katı tip kontrolü) + `vite build` → `dist/` |
| `npm run preview` | Üretim derlemesini `:4173` üzerinde sunar |
| `npm run lint` | ESLint |
| `npm run test` | Vitest (jsdom) birim ve bileşen testleri |
| `npm run typecheck` | Yalnızca tip kontrolü |

### Ortam değişkenleri

| Değişken | Varsayılan | Amaç |
|---|---|---|
| `VITE_API_BASE_URL` | `/api/v1` | Tarayıcının kullandığı API yolu (derleme zamanı) |
| `VITE_PROXY_TARGET` | `http://localhost:8800` | Geliştirme/önizleme proxy hedefi |

Docker'da nginx `/api/` ve `/.well-known/` isteklerini `http://gateway:8800` adresine iletir.

### Docker

`Dockerfile`, `node:26-alpine` ile derler ve `dist/` klasörünü `nginx:1.29-alpine` ile, root olmayan
`nginx` kullanıcısıyla 80 numaralı portta sunar (compose `5173:80` eşler). `nginx.conf`: SPA geri
dönüşü, gzip, güvenlik başlıkları (CSP vb.), `client_max_body_size 1m`, `/healthz`.

### Yapı

`src/api` (tipli istemci ve servis uçları), `src/components` (shadcn/ui, düzen, ortak bileşenler,
grafikler, ödeme görselleştirmeleri), `src/hooks`, `src/i18n` (aynı anahtar setine sahip `en.json` ve
`tr.json`), `src/lib` (para, yetki matrisi, yaşam döngüsü, idempotency), `src/pages` (tembel yüklenen
sayfalar), `src/providers`, `src/routes` (rota korumaları ve menü).

### Sayfalar

Giriş, Kayıt, Gösterge paneli (müşteri / personel), Hesaplar ve hesap detayı, Cüzdanlar, Para transferi
(transfer / yatırma / çekme), İşlem geçmişi (CSV/PDF), Ödeme detayı (canlı sorgulama, iptal / iade /
ters kayıt), Ödeme yaşam döngüsü (durum diyagramı + servis kulvarları), Defter gezgini (mizan dahil),
Dolandırıcılık izleme ve manuel inceleme (YZ açıklaması), Mutabakat, Kafka olay gezgini, Servis
sağlığı, Denetim kayıtları, Yönetici ayarları, Hata simülasyonu, Bildirimler. Her sayfanın kullandığı
uçlar yukarıdaki İngilizce tabloda listelenmiştir.

### Temel davranışlar

* **Para** – tutarlar her yerde metindir; `^\d{1,10}(\.\d{1,2})?$` ile doğrulanır, BigInt kuruş
  birimiyle karşılaştırılır ve `Intl.NumberFormat` ile biçimlendirilir. Kayan nokta aritmetiği yoktur.
* **Idempotency** – para hareketi yapan her POST, gönderim başına bir `crypto.randomUUID()` anahtarı
  alır; ağ hatası/zaman aşımı sonrası aynı veri **aynı anahtarla** güvenle yeniden gönderilir.
* **Kimlik doğrulama** – erişim token'ı bellekte, yenileme token'ı localStorage'da; `TOKEN_EXPIRED`
  durumunda tek bir ortak yenileme ve tek bir yeniden deneme yapılır.
* **Hatalar** – hata kodları çevrilir, korelasyon kimliği bildirimlerde gösterilir.
* **Dil / tema** – EN/TR seçici ve açık/koyu/sistem teması kalıcıdır.
