# FinFlow – Requirements / Gereksinimler

> **Educational simulation.** FinFlow never processes real money, never connects to real bank
> accounts, and uses synthetic data only. It makes **no** regulatory or PCI DSS compliance claims.
>
> **Eğitim amaçlı simülasyon.** FinFlow gerçek para işlemez, gerçek banka hesaplarına bağlanmaz ve
> yalnızca sentetik veri kullanır. Herhangi bir yasal uyumluluk veya PCI DSS sertifikası iddiası yoktur.

Each requirement has a stable ID that is referenced from `TASKS.md`, tests and ADRs.
Her gereksinimin `TASKS.md`, testler ve ADR'lerde referans verilen kalıcı bir kimliği vardır.

---

## 1. Functional requirements (English)

### FR-ACC – Customers & accounts
| ID | Requirement |
|----|-------------|
| FR-ACC-1 | Customer registration, login (JWT access + refresh), customer profile. |
| FR-ACC-2 | A customer may own multiple accounts of type `CHECKING`, `SAVINGS`, `WALLET`. |
| FR-ACC-3 | Account fields: id, customer_id, account_number, currency, available_balance, reserved_balance, status, created_at. |
| FR-ACC-4 | Account freezing / unfreezing (operator, admin) and closing (only with zero balances). |
| FR-ACC-5 | Account transaction history (append-only balance movements). |
| FR-ACC-6 | Multiple currencies (`USD`, `EUR`, `GBP`, `TRY`); transfers only between accounts of the same currency. |

### FR-PAY – Payments
| ID | Requirement |
|----|-------------|
| FR-PAY-1 | Account-to-account and wallet-to-wallet transfers. |
| FR-PAY-2 | Simulated deposits and withdrawals (against a ledger system cash account). |
| FR-PAY-3 | Scheduled transfers executed by Celery beat when due. |
| FR-PAY-4 | Cancellation while permitted (before funds are captured). |
| FR-PAY-5 | Reversal of completed payments (operator/admin) with compensating ledger entries. |
| FR-PAY-6 | Refunds (full or partial, never above the original amount) initiated by the recipient. |
| FR-PAY-7 | Lifecycle `CREATED → VALIDATING → FRAUD_CHECK → FUNDS_RESERVED → PROCESSING → COMPLETED`, plus `FAILED`, `REVERSING`, `REVERSED`, `CANCELLED`; only valid transitions are allowed; full state history stored. |
| FR-PAY-8 | Asynchronous processing (`202 Accepted`) and status polling. |

### FR-LED – Double-entry ledger (source of truth)
| ID | Requirement |
|----|-------------|
| FR-LED-1 | Every posting has balanced debit and credit lines per currency. |
| FR-LED-2 | Journal entries and lines are append-only and immutable (enforced by DB triggers). |
| FR-LED-3 | Atomic posting in a single PostgreSQL transaction inside the Ledger Service. |
| FR-LED-4 | Unique financial references (idempotent posting). |
| FR-LED-5 | Reversals are new compensating entries; originals are never changed. |
| FR-LED-6 | Negative balances are rejected unless the ledger account policy allows it. |
| FR-LED-7 | `NUMERIC` in PostgreSQL and `Decimal` in Python; floats are rejected at every boundary. |

### FR-IDEM – Idempotency
| ID | Requirement |
|----|-------------|
| FR-IDEM-1 | `Idempotency-Key` header is required on all money-moving `POST` endpoints. |
| FR-IDEM-2 | Same key + same payload → same payment reference and response, no duplicate transfer. |
| FR-IDEM-3 | Same key + different payload → HTTP `409 IDEMPOTENCY_KEY_REUSED`. |
| FR-IDEM-4 | Concurrent requests with the same key cannot bypass protection (DB unique constraint). |
| FR-IDEM-5 | Keys scoped by authenticated client **and** operation; persistent fingerprints and responses. |
| FR-IDEM-6 | Documented retention policy (default 24 h, configurable); Redis is only an optimisation. |

### FR-SAGA / FR-OUT / FR-EVT – Distributed workflow & messaging
| ID | Requirement |
|----|-------------|
| FR-SAGA-1 | Orchestrated saga: validate → fraud → reserve → ledger post → capture → complete → notify. |
| FR-SAGA-2 | Compensation: release reservations, post reversal entries, set status, record reason, publish failure events. |
| FR-SAGA-3 | Saga state persisted; workflows resume after restarts; timed-out steps are re-sent idempotently. |
| FR-OUT-1 | Transactional outbox in every service that publishes events. |
| FR-OUT-2 | Relay publishes asynchronously, tracks state, retries with backoff, survives interruption. |
| FR-OUT-3 | Idempotent consumers via an inbox / processed-events table. |
| FR-EVT-1 | Versioned event contracts with event_id, event_type, schema_version, timestamp, correlation_id, causation_id, producer, payload. |
| FR-EVT-2 | Consumer groups, partition key strategy, retry topic with exponential backoff, DLQ, lag monitoring, replay protection. |

### FR-CON – Concurrency & consistency
| ID | Requirement |
|----|-------------|
| FR-CON-1 | No double spending, lost updates or negative balances under concurrency (row locks + CHECK constraints). |
| FR-CON-2 | Concurrency tests against real PostgreSQL prove simultaneous requests cannot spend the same funds. |
| FR-CON-3 | Redis locks are never a substitute for database correctness. |

### FR-FRD – Fraud detection (educational)
| ID | Requirement |
|----|-------------|
| FR-FRD-1 | Rules: large amount, velocity, new account, spending pattern change, repeated failures, new beneficiary, unusual frequency. |
| FR-FRD-2 | Isolation Forest trained on synthetic data; anomaly score combined with rule signals. |
| FR-FRD-3 | Risk levels `LOW`, `MEDIUM`, `HIGH`, `CRITICAL`; structured explanations. |
| FR-FRD-4 | Manual review workflow for analysts. |
| FR-FRD-5 | Optional configurable LLM for human-readable explanations; the LLM never affects balances or decisions. |

### FR-REC – Reconciliation
| ID | Requirement |
|----|-------------|
| FR-REC-1 | Periodic checks: trial balance, account balances vs ledger, pending payments, stuck sagas, unpublished outbox, expired reservations. |
| FR-REC-2 | Reports + discrepancies + alerts; never silently modifies ledger data; admin review workflow. |

### FR-SEC – Security
| ID | Requirement |
|----|-------------|
| FR-SEC-1 | JWT (RS256) access & refresh tokens, refresh rotation and revocation. |
| FR-SEC-2 | Roles: `CUSTOMER`, `OPERATOR`, `FRAUD_ANALYST`, `AUDITOR`, `ADMIN`; object-level authorization. |
| FR-SEC-3 | Password hashing, rate limiting, input validation, audit logging, sensitive data masking, env-based secrets. |

### FR-RPT – Reporting
| ID | Requirement |
|----|-------------|
| FR-RPT-1 | Statements, transaction history, daily summaries, failed payments, fraud alerts, reconciliation, volume stats. |
| FR-RPT-2 | CSV and PDF export; filtering, pagination, search, date ranges. |

### FR-UI – Frontend
| ID | Requirement |
|----|-------------|
| FR-UI-1 | React + TypeScript + Tailwind + shadcn/ui + Recharts + TanStack Query, dark/light mode, **English/Turkish** UI. |
| FR-UI-2 | All pages listed in the specification; all metrics from real backend endpoints. |
| FR-UI-3 | Payment lifecycle visualization showing participating services. |

### FR-SIM – Failure simulation
| ID | Requirement |
|----|-------------|
| FR-SIM-1 | Admin UI to simulate service crash, ledger outage, Kafka interruption, duplicate events/requests, timeouts, delays, fraud rejection, concurrent withdrawals, saga failure, notification failure. |
| FR-SIM-2 | Demonstrate recovery with no lost money and no duplicate transfers. |

## 2. Non-functional requirements
| ID | Requirement |
|----|-------------|
| NFR-1 | Clean architecture, DDD, SOLID, typed Python, service-layer business logic. |
| NFR-2 | Structured JSON logs with correlation IDs; OpenTelemetry tracing; Prometheus metrics; Grafana dashboards. |
| NFR-3 | Health (`/health/live`) and readiness (`/health/ready`) probes; graceful shutdown. |
| NFR-4 | Circuit breakers, retries with exponential backoff and jitter. |
| NFR-5 | `docker compose up --build` starts the whole platform with seeded synthetic data. |
| NFR-6 | ≥ 85 % coverage on critical financial logic; real PostgreSQL integration tests. |
| NFR-7 | Reproducible Locust benchmarks; no invented numbers. |
| NFR-8 | Source, comments, docs and UI available in **English and Turkish**. |

## 3. Out of scope
Real payment rails, card processing, FX conversion, regulatory reporting, KYC/AML providers.

---

## 4. Türkçe özet

### Fonksiyonel gereksinimler
- **FR-ACC (Müşteri ve hesaplar):** Kayıt, giriş (JWT erişim + yenileme), müşteri profili; müşteri başına
  birden fazla vadesiz (`CHECKING`), vadeli/birikim (`SAVINGS`) ve dijital cüzdan (`WALLET`) hesabı;
  hesap dondurma/çözme ve kapatma (yalnızca sıfır bakiyede); hesap hareket geçmişi; çoklu para birimi
  (USD, EUR, GBP, TRY) ancak transferler yalnızca aynı para birimindeki hesaplar arasında.
- **FR-PAY (Ödemeler):** Hesaptan hesaba ve cüzdandan cüzdana transfer, simüle para yatırma/çekme,
  zamanlanmış transferler, izin verilen durumlarda iptal, tamamlanan ödemelerin ters kaydı (reversal),
  alıcı tarafından başlatılan iade (refund); geçerli durum geçişleri ve tam durum geçmişi; asenkron
  işlem (`202 Accepted`) ve durum sorgulama.
- **FR-LED (Çift taraflı defter):** Her kayıt para birimi bazında dengeli borç/alacak satırlarına sahiptir;
  yevmiye kayıtları yalnızca eklenebilir ve değiştirilemez (veritabanı tetikleyicileriyle zorlanır);
  atomik kayıt; benzersiz finansal referans; ters kayıtlar yeni telafi kayıtlarıdır; politika izin
  vermedikçe negatif bakiye reddedilir; `NUMERIC` + `Decimal`, kayan nokta asla kullanılmaz.
- **FR-IDEM (Idempotency):** Para hareketi yapan tüm `POST` uçlarında `Idempotency-Key` zorunludur; aynı
  anahtar + aynı içerik aynı sonucu döner, farklı içerik `409` döner; eşzamanlı istekler veritabanı
  benzersizlik kısıtıyla engellenir; anahtarlar istemci ve işlem bazında kapsamlanır; saklama süresi
  varsayılan 24 saattir. Redis yalnızca optimizasyondur.
- **FR-SAGA / FR-OUT / FR-EVT:** Orkestrasyonlu saga, telafi adımları, yeniden başlatma sonrası devam;
  her serviste transactional outbox; idempotent tüketiciler (inbox); sürümlenmiş olay sözleşmeleri,
  tüketici grupları, bölümleme anahtarı stratejisi, retry topic + üstel geri çekilme, DLQ, lag izleme.
- **FR-CON (Eşzamanlılık):** Çift harcama, kayıp güncelleme ve negatif bakiye satır kilitleri ve CHECK
  kısıtlarıyla engellenir; gerçek PostgreSQL üzerinde eşzamanlılık testleri.
- **FR-FRD (Dolandırıcılık tespiti – eğitim amaçlı):** Kural tabanlı sinyaller + sentetik veriyle
  eğitilmiş Isolation Forest; `LOW/MEDIUM/HIGH/CRITICAL` risk seviyeleri; manuel inceleme; isteğe bağlı
  LLM açıklaması (LLM asla bakiye veya karar üzerinde etkili değildir).
- **FR-REC (Mutabakat):** Periyodik kontroller, raporlar, uyumsuzluk kayıtları ve yönetici inceleme akışı;
  defter kayıtları asla sessizce değiştirilmez.
- **FR-SEC (Güvenlik):** RS256 JWT, rol tabanlı ve nesne düzeyinde yetkilendirme, parola özetleme, hız
  sınırlama, girdi doğrulama, denetim kaydı, hassas veri maskeleme, ortam değişkeniyle yapılandırma.
- **FR-RPT (Raporlama):** Hesap ekstresi, işlem geçmişi, günlük özet, başarısız ödemeler, dolandırıcılık
  uyarıları, mutabakat raporları; CSV/PDF dışa aktarma, filtreleme, sayfalama, arama, tarih aralığı.
- **FR-UI (Arayüz):** Kurumsal bankacılık paneli, açık/koyu tema, İngilizce/Türkçe arayüz; tüm metrikler
  gerçek API uçlarından gelir.
- **FR-SIM (Hata simülasyonu):** Yönetici arayüzünden servis çökmesi, defter servisinin erişilemezliği,
  Kafka kesintisi, yinelenen olay/istek, zaman aşımı, gecikmeli olay, dolandırıcılık reddi, eşzamanlı
  para çekme, saga hatası ve bildirim hatası simülasyonu; para kaybı veya çift transfer olmadan kurtarma.

### Fonksiyonel olmayan gereksinimler
Temiz mimari, DDD, SOLID, tip ipuçları; yapılandırılmış loglar, korelasyon kimlikleri, OpenTelemetry,
Prometheus, Grafana; sağlık/hazırlık uçları; devre kesici ve üstel geri çekilmeli yeniden deneme;
`docker compose up --build` ile tek komutla çalışma; kritik finansal mantıkta ≥ %85 test kapsamı;
tekrarlanabilir Locust ölçümleri (uydurma sonuç yok); İngilizce ve Türkçe dokümantasyon ve arayüz.
