# Architecture Decision Records / Mimari Karar Kayıtları

| # | Decision / Karar |
|---|---|
| [0001](0001-kafka-event-backbone.md) | Why Kafka was selected / Kafka neden seçildi |
| [0002](0002-double-entry-ledger.md) | Why double-entry bookkeeping / Çift taraflı defter neden |
| [0003](0003-transactional-outbox.md) | Why the transactional outbox is necessary / Outbox neden gerekli |
| [0004](0004-idempotency-keys.md) | Why idempotency is required / Idempotency neden gerekli |
| [0005](0005-redis-not-source-of-truth.md) | Why Redis is not the financial source of truth / Redis neden doğruluk kaynağı değil |
| [0006](0006-saga-orchestration.md) | Why saga orchestration / Saga orkestrasyonu neden |
| [0007](0007-consistency-boundaries.md) | Where strong and eventual consistency are used / Güçlü ve nihai tutarlılık nerede |
| [0008](0008-double-spending-prevention.md) | How double spending is prevented / Çift harcama nasıl önlenir |
| [0009](0009-kafka-transactions-and-schema-registry.md) | Kafka transactions and a schema registry / Kafka transaction'ları ve şema kaydı |
| [0010](0010-cdc-relay-and-event-sourced-read-model.md) | CDC outbox publisher and an event-sourced read model / CDC outbox yayımlayıcısı ve olay kaynaklı okuma modeli |
| [0011](0011-helm-and-operator-production-profile.md) | Helm chart with a CloudNativePG + Strimzi production profile / CloudNativePG + Strimzi üretim profilli Helm chart |
| [0012](0012-oidc-single-sign-on.md) | Single sign-on with OpenID Connect / OpenID Connect ile tek oturum açma |
| [0013](0013-secrets-from-vault.md) | Secrets from HashiCorp Vault / Gizli bilgiler HashiCorp Vault'tan |
| [0014](0014-mtls-with-linkerd.md) | Mutual TLS between services with Linkerd / Linkerd ile servisler arası karşılıklı TLS |
| [0015](0015-tenant-ledger-shards.md) | Per-tenant ledger shards with inter-entity clearing / Kiracı bazlı defter parçaları ve şirketler arası takas |
