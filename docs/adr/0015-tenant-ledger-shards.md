# ADR-0015: Per-tenant ledger shards with inter-entity clearing / Kiracı bazlı defter parçaları ve şirketler arası takas

* Status: Accepted · Date: 2026-12-06

## Context
The ledger is one PostgreSQL database. Every posting locks rows in it, so its write capacity and its size set the
upper limit for the whole bank. A banking group also keeps **separate books per legal entity**: a subsidiary's
customers and balances belong to that subsidiary, and money moving between two entities of the group is an
intercompany transaction, not an internal transfer.

Both needs point to the same split: partition the ledger by **tenant**, where a tenant is a legal entity of the
group, and give each entity's books their own database.

## Decision
* **Tenants.** An account belongs to a tenant, chosen when the account is opened (`tenant`, default `finflow`;
  allowed values come from the account service's `TENANTS`). `GET /api/v1/accounts/tenants` lists them, and
  `finflow.account.created` carries the tenant as a new optional field.
* **Shards.**
  * Shard 0 is the ledger's `DATABASE_URL`. Extra shards are listed in `LEDGER_SHARDS` (`1=<url>,2=<url>`), and
    `TENANT_SHARDS` (`acme=1`) maps tenants to shards. Unlisted tenants stay in shard 0.
  * A customer's ledger account is opened in its tenant's shard. A directory table in shard 0,
    `ledger_account_shards`, records which shard holds which account.
  * `SYSTEM:*` accounts exist in every shard.
  * Shard 0 also keeps everything that is not per-entity: the outbox and inbox, FX revaluation runs and the
    directory.
* **Splitting an entry** (`domain/sharding.py`, deterministic). The split is done for each currency group of the
  entry:
  * If all customer lines are in one shard (the normal case), the whole group goes there.
  * If customer lines are in several shards (an inter-entity transfer):
    * The system lines go to a *hub*, the shard of the first customer line.
    * Every other shard is balanced against the hub through clearing accounts `SYSTEM:INTERSHARD:<peer>:<CUR>`,
      booked on both sides in opposite directions. This is the due-to / due-from pair of intercompany accounting.
  * Every part is balanced on its own, so INV-1 holds in every shard. All parts share the entry's reference.
* **Posting the parts** (`services/sharded_posting.py`):
  1. Every part is locked and planned first: secondary shards in ascending order, shard 0 last. Concurrent postings
     therefore take cross-shard locks in the same order, which rules out deadlock cycles. Nothing is committed in
     this step, and a rejected part (for example insufficient funds) rolls everything back.
  2. The secondary shards commit.
  3. Shard 0 commits together with the inbox record and the reply event.

  A crash between steps 2 and 3 leaves the Kafka offset uncommitted, so the command is redelivered. The redelivery
  finds the secondary parts already posted (`UNIQUE(reference)`), replays them idempotently, and completes shard 0.
  Reversals work the same way: every part is reversed in its own shard.
* **Reading.**
  * The API merges results from all shards. Each entry carries `shard`.
  * The trial balance reports each shard (`shards`) and each clearing pair (`intershard`, with `mirrored`).
    `all_balanced` requires every shard to balance and every clearing pair to mirror.
  * In the balances report, the `SYSTEM:*` accounts of shards other than 0 appear as `ref@shard`.
* **FX revaluation** stays consolidated. Positions are summed across shards, and the revaluation entry is booked in
  shard 0.
* **Reconciliation.** `check_trial_balance` adds a CRITICAL finding for an unbalanced shard (`ledger_shard`) and for
  clearing that does not mirror (`intershard_clearing`). This covers the commit window that redelivery normally
  closes.
* **Deployment.**
  * Compose runs with shard 1 = `finflow_ledger_s1` and `acme` → shard 1.
  * In Helm, `ledger.shards` and `ledger.tenantShards` control the shards. The operators profile adds one
    CloudNativePG cluster per extra shard (`finflow-ledger-s<N>-db`), and the bundled profile creates the
    databases.
  * Vault seeds and rotates `LEDGER_SHARDS` along with `DATABASE_URL`.

### Considered and rejected
* **Two-phase commit (`PREPARE TRANSACTION`).** It needs `max_prepared_transactions` on every server and a recovery
  process for in-doubt transactions, and a coordinator crash can leave locks held. With a deterministic split,
  idempotent parts and redelivery, the bank converges without 2PC, and reconciliation proves that it did.
* **Partitioning Kafka topics by tenant.** Messages stay keyed by `payment_id`, so ordering is still per payment.
  A tenant key would turn a large entity into a hot partition and would split an inter-entity payment's messages
  across keys.
* **Hash sharding by account.** It spreads load evenly, but every transfer would become cross-shard, and the shards
  would no longer match the legal entities' books.

## Consequences
* ✅ The ledger's write load and data are split by entity. Each entity's books are a complete, balanced ledger on
  their own server, and inter-entity balances are visible as clearing pairs.
* ✅ No application changes outside the ledger and the account service. The saga, payment and reporting flows see
  one ledger posting per payment, as before.
* ⚠️ An inter-entity posting touches two databases. Its latency is the slower shard plus a second commit, and between
  the two commits a reader can briefly see one part without the other. Redelivery completes the entry, and
  reconciliation flags it if it does not.
* ⚠️ Moving a tenant to another shard is a data migration: copy the accounts and journal, then update the
  directory. There is no tooling for it yet.
* Verified: `make shard-check` 12/12 against the stack, with an acme account, an inter-entity transfer, its reversal
  and reconciliation BALANCED with two shards. The e2e suite passes 39/39 with sharding on, and 6 integration tests
  run on two real shards.

## Türkçe özet
* Kiracı, bankacılık grubunun bir şirketidir. Her hesap açılırken bir kiracıya bağlanır, ve her şirketin defteri
  kendi veritabanında (parçasında) tutulur. Parça 0, outbox/inbox, kur farkı çalıştırmaları ve hesap → parça
  dizini için de kullanılır.
* Şirketler arası transferde kayıt para birimi grubu başına bölünür. Her parça kendi içinde dengededir, ve iki
  taraf `SYSTEM:INTERSHARD:<karşı parça>:<PB>` takas hesaplarıyla birbirini aynalar (şirketler arası
  alacak/borç).
* Önce tüm parçalar kilitlenir ve planlanır. Sonra ikincil parçalar commit edilir; parça 0 en son, inbox ve yanıtla
  birlikte commit edilir. Arada çökme olursa komut yeniden teslim edilir ve kayıt idempotent biçimde tamamlanır.
  2PC kullanılmaz; mutabakat, dengesiz parçayı ve aynalanmayan takası kritik bulgu olarak raporlar.
* Doğrulama: `make shard-check` 12/12, sharding açıkken e2e 39/39.
