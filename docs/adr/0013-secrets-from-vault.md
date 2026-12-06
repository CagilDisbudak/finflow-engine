# ADR-0013: Secrets from HashiCorp Vault / Gizli bilgiler HashiCorp Vault'tan

* Status: Accepted · Date: 2026-12-06

## Context
Every service received its database URL (including the password), the internal API token and its Django key as
environment variables, set in compose or in a Kubernetes Secret. Anyone who could read the compose file,
`docker inspect` or the pod spec could read every service's credentials. Rotation meant editing configuration and
redeploying everything at once.

## Decision
**Compose (`docker-compose.vault.yml`; `make vault-up`, `vault-check`, `vault-rotate`, `vault-down`):**
* A Vault server holds one KV v2 entry per service: `secret/finflow/<service>`.
* `vault-init` seeds the missing entries. For each service it also creates a policy that can **read only its own
  path**, and an orphan, periodic token. The token is put in a shared volume, read-only for the services.
* Each entrypoint runs `python -m finflow_common.vault env` before anything else. That command reads the service's
  entry with its own token and exports the values. The compose variables are blank, so `docker inspect` shows no
  secret. The application code is unchanged.
* `make vault-rotate` sets new passwords for all eight database roles (`ALTER ROLE`, written as a quoted literal
  because utility statements take no bind parameters) and a new internal token. It stores them in Vault and
  recreates the services, which then read the new values.
* `make vault-down` restores the compose defaults, so the plain stack works again.

**Kubernetes:**
* `secrets.externalSecrets.enabled` renders an External Secrets `ExternalSecret`. It builds `finflow-secrets` from
  one Vault entry in which every key is a property. The pods keep reading the same Secret.
* Alternatively, `existingSecret` lets you manage the Secret yourself.

**Verification:**
* `make vault-check` (16/17 checks). It confirms that:
  * every entry exists;
  * no container has a secret in its environment;
  * payment's token reads its own entry, and gets 403 for ledger, identity and gateway;
  * the password stored in Vault opens payment's database;
  * after `vault-rotate`, the old compose password is refused.
* e2e 39/39 with Vault, after rotation, and after `vault-down`.
* Unit tests cover shell quoting through `eval`, and an idempotent bootstrap that seeds only missing secrets and
  creates one policy and one token per service.
* `make helm-check` validates the External Secrets profile against the CRD schema.

**Scope:** Vault runs in **dev mode** (in memory, known root token). That is a demo, not an operating model.
Production would use Vault HA with Raft storage, auto-unseal through a KMS, Kubernetes auth instead of token files,
and short-lived database credentials from the database secrets engine.

## Consequences
* ✅ Credentials leave the configuration. Each service can read only its own entry. Rotation is one command.
* ⚠️ Services read their secrets only when they start, so a rotation requires a restart (`vault-rotate` does it).
  Dynamic credentials would remove that need.
* ⚠️ If Vault (dev mode) restarts, it loses its data. `vault-init` reseeds it on the next `up`.

## Türkçe özet
**Compose:**
* Her servisin gizli bilgisi Vault'ta kendi yolundadır. Servis jetonu yalnızca o yolu okuyabilir.
* Giriş betikleri değerleri açılışta Vault'tan okur; compose değişkenleri boştur.
* `make vault-rotate` sekiz veritabanı parolasını ve iç jetonu yeniler, sonra servisleri yeniden oluşturur.
* `make vault-down` compose varsayılanlarına döner.

**Kubernetes:** External Secrets desteği vardır.

**Doğrulama:**
* 17 Vault kontrolü.
* e2e 39/39: Vault ile, rotasyondan sonra ve geri dönüşte.

**Kapsam:** Burada Vault dev modunda çalışır ve yalnızca bir demodur. Üretimde HA, otomatik mühür açma ve
Kubernetes kimlik doğrulaması kullanılır.
