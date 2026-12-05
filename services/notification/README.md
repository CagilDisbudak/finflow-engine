# Notification Service / Bildirim Servisi

Part of **FinFlow**, an educational distributed banking simulation (no real money).
**FinFlow** eğitim amaçlı dağıtık bankacılık simülasyonunun parçasıdır (gerçek para yoktur).

| | |
|---|---|
| Package / Paket | `notification_service` |
| Port | 8807 |
| Database / Veritabanı | `finflow_notification` |
| Consumer group / Tüketici grubu | `notification-service` |
| Consumes / Tüketir | `notification.requested` |
| Produces / Üretir | `notification.sent` (outbox) |

## Behaviour / Davranış
* Renders bilingual (EN + TR) templates `PAYMENT_COMPLETED`, `PAYMENT_RECEIVED`, `PAYMENT_FAILED`,
  `PAYMENT_REVERSED`, `FRAUD_REVIEW` with params `amount` (Decimal string), `currency`, `reason`.
  / Şablonlar İngilizce ve Türkçe işlenir; tutarlar yalnızca `Decimal` olarak biçimlendirilir.
* One row per channel: `IN_APP` is stored (`DELIVERED`); `EMAIL` is **simulated** – logged with a masked
  address and stored as `SENT`. Nothing leaves the system. / E-posta simüle edilir, maskeli adresle loglanır.
* Idempotent: inbox (`processed_events`) + `UNIQUE(event_id, channel)`; each new row writes
  `notification.sent` to the outbox in the same transaction. / Aynı olay iki kez işlenmez.
* Failure simulation: `chaos:notification:fail_processing` (or `unavailable`) → `RetryableError` →
  `retry.notification-service` → `dlq.notification-service`. Payments are unaffected.
  Unknown templates go straight to the DLQ. / Bilinmeyen şablon doğrudan DLQ'ya gider.

## API (`/api/v1/notifications`, own notifications only / yalnızca kendi bildirimleri)
* `GET /notifications?page=&page_size=&channel=IN_APP|EMAIL&unread=true|false`
* `POST /notifications/{id}/read` – idempotent; other users' ids return `404`.
* `GET /notifications/unread-count` → `{"count": n}` (unread `IN_APP` rows).
* Internal: `GET /internal/v1/outbox/stats` (`X-Internal-Token`).

## Run / Çalıştırma
```bash
./entrypoint.sh api|worker|migrate
cd services/notification && ../../.venv/bin/python -m pytest --cov=notification_service -q
../../.venv/bin/ruff check .
```
