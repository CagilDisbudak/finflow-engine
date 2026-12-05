# Security Policy / Güvenlik Politikası

> FinFlow is an **educational simulation**. It is not certified for, and makes no claim of compliance with,
> PCI DSS, PSD2, SOC 2 or any banking regulation. Do not use it with real customer data or real money.
>
> FinFlow **eğitim amaçlı bir simülasyondur**. PCI DSS, PSD2, SOC 2 veya herhangi bir bankacılık
> düzenlemesine uyumluluk iddiası yoktur. Gerçek müşteri verisi veya gerçek parayla kullanmayın.

## Reporting a vulnerability / Güvenlik açığı bildirimi
Please open a private security advisory on GitHub (Security → Advisories) instead of a public issue. We aim to
respond within 7 days. / Lütfen herkese açık issue yerine GitHub üzerinden gizli bir güvenlik bildirimi açın.

## Security design / Güvenlik tasarımı
* **Authentication**: RS256 JWT access (15 min) + refresh (7 days) tokens with rotation and blacklist; JWKS
  endpoint; services verify tokens themselves (defence in depth) in addition to the gateway.
* **Authorization**: roles `CUSTOMER`, `OPERATOR`, `FRAUD_ANALYST`, `AUDITOR`, `ADMIN`; object-level checks in
  every service (unauthorized objects return 404 to avoid existence leaks).
* **Passwords**: Django password hashers (PBKDF2-SHA256 by default), password policy, login lockout after 5
  failures, uniform error messages.
* **Rate limiting**: Redis sliding window at the gateway (stricter on auth and payment writes) + DRF throttling
  on auth endpoints.
* **Input validation**: Pydantic / DRF serializers; amounts must be strings (floats rejected); strict enums.
* **Audit logging**: every security- or money-relevant action emits `audit.recorded` through the outbox into an
  append-only store (DB trigger prevents updates/deletes).
* **Sensitive data masking**: passwords/tokens never logged; account numbers, e-mails and phone numbers masked
  in logs and audit details; OpenTelemetry collector drops authorization headers.
* **Secrets**: only via environment variables / Kubernetes secrets; `.env.example` contains demo-only values;
  `.gitignore` excludes `.env`, keys and PEM files. The identity service can generate a local key pair for demos.
* **Internal APIs**: `/internal/v1/*` require a shared service token and are never routed by the gateway. In
  production use mTLS / a service mesh and per-service credentials.
* **Network**: Kubernetes NetworkPolicies default-deny ingress; containers run as non-root.
* **Failure injection** is disabled unless `CHAOS_ENABLED=true` (never enable outside the demo).
* **LLM usage**: optional, explanation-only; receives no names, e-mails or account numbers and never influences
  decisions or balances.

## Known limitations / Bilinen sınırlamalar
* The refresh token is stored in browser `localStorage` for simplicity (an httpOnly, SameSite cookie is
  preferable in production).
* Demo users share a password from `DEMO_USER_PASSWORD`.
* Single-broker Kafka and single-node PostgreSQL in the local stack; no encryption in transit inside the compose network.
