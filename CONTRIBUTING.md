# Contributing / Katkıda Bulunma

Thanks for helping improve FinFlow! / FinFlow'a katkınız için teşekkürler!

## Ground rules / Temel kurallar
1. **Financial correctness first.** Any change touching money must keep the invariants in `ARCHITECTURE.md §4`
   and come with tests against real PostgreSQL (no mocked databases for locking/transaction behaviour).
2. Never use floats for money (`Decimal` / `NUMERIC` only); never update or delete journal entries.
3. New events: add the schema to `libs/finflow-common/finflow_common/events/schemas.py`, register it in
   `catalog.py`, regenerate `docs/events.md` (`python -m finflow_common.events.docgen > docs/events.md`).
   Breaking changes require a new `schema_version`.
4. Consumers must be idempotent (inbox + natural keys).
5. User-facing text in **English and Turkish** (frontend locale files must keep identical keys – a test enforces this).
6. Record significant decisions as an ADR in `docs/adr/`.

## Development / Geliştirme
```bash
make venv            # Python 3.12 virtualenv with all service dependencies
docker compose up -d postgres redis kafka kafka-init   # infrastructure only
make test            # all Python suites
make test-ledger     # one service
make frontend-test   # lint + unit tests + build
make up && make e2e  # full stack + end-to-end invariant checks
```

## Pull requests
* Branch from `main`, keep PRs focused, update `TASKS.md` and docs.
* CI must pass: ruff, all test suites (with PostgreSQL), frontend lint/test/build, Docker builds.
* Describe how you verified the change (tests, scenario runs).

## Türkçe
Para ile ilgili her değişiklik değişmezleri korumalı ve gerçek PostgreSQL üzerinde testlerle gelmelidir. Yeni
olaylar ortak kütüphanedeki şema ve kataloğa eklenmeli, tüketiciler idempotent olmalı, arayüz metinleri hem
İngilizce hem Türkçe olmalıdır. Önemli kararlar `docs/adr/` altında ADR olarak kaydedilir.
