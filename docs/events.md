# Kafka Event Contracts / Kafka Olay Sözleşmeleri

> Generated from `finflow_common/events/catalog.py` and `schemas.py` – do not edit by hand.
> `finflow_common/events` kodundan üretilmiştir – elle düzenlemeyin.

## Envelope / Zarf

| Field | Type | Description | Açıklama |
|---|---|---|---|
| `event_id` | UUID | Unique message id (dedupe key) | Benzersiz mesaj kimliği (tekilleştirme) |
| `event_type` | string | Catalog type, e.g. `funds.reserved` | Katalog tipi |
| `schema_version` | int | Payload schema version | İçerik şema sürümü |
| `occurred_at` | ISO-8601 UTC | Creation time | Oluşturulma zamanı |
| `correlation_id` | string | Business flow id | İş akışı kimliği |
| `causation_id` | string? | Id of the causing message | Sebep olan mesajın kimliği |
| `producer` | string | Producing service | Üreten servis |
| `key` | string | Partition key | Bölümleme anahtarı |
| `payload` | object | Type-specific body | Tipe özel içerik |

## Headers / Başlıklar

| Header | Description | Açıklama |
|---|---|---|
| `event_type`, `schema_version`, `correlation_id`, `event_id` | Envelope metadata (routing without parsing) | Zarf meta verisi (ayrıştırmadan yönlendirme) |
| `traceparent` | W3C trace context | W3C iz bağlamı |
| `schema_subject`, `schema_id` | Registry subject and id of the message's JSON Schema | Mesajın JSON Schema'sının kayıt subject'i ve kimliği |
| `x-original-topic`, `x-attempt`, `x-error`, … | Retry/DLQ bookkeeping | Retry/DLQ bilgileri |

## Delivery and contracts / Teslimat ve sözleşmeler

* Outbox relays publish each batch in **one Kafka transaction**; consumers read `read_committed`, so a batch is visible completely or not at all. Moving a failed message to its retry/DLQ topic and committing its offset is one transaction too (read-process-write). See ADR-0009.
* Every event type is registered in the **schema registry** (Karapace, Confluent API, `http://localhost:18081`) as subject `finflow.<event_type>.v<schema_version>` with `BACKWARD_TRANSITIVE` compatibility; snapshots live in `contracts/schemas/` (`make schemas`).
* Relay partileri **tek Kafka transaction'ında** yayımlanır; tüketiciler `read_committed` okur. Başarısız mesajın retry/DLQ'ya taşınması ve ofsetinin commit'i de tek transaction'dır. Her olay tipi şema kaydında `finflow.<olay>.v<sürüm>` subject'iyle `BACKWARD_TRANSITIVE` uyumlulukla kayıtlıdır.

## Topics / Topic'ler

| Topic | Partitions | Key | Description | Açıklama |
|---|---|---|---|---|
| `account.commands` | 6 | `payment_id` | Commands for account | account komutları |
| `account.created` | 6 | `account_id` | A bank account or wallet was opened. | Bir banka hesabı veya cüzdan açıldı. |
| `account.status_changed` | 6 | `account_id` | Account frozen, unfrozen or closed. | Hesap donduruldu, çözüldü veya kapatıldı. |
| `account.validated` | 6 | `payment_id` | Accounts are valid for the payment. | Hesaplar ödeme için geçerli. |
| `account.validation_failed` | 6 | `payment_id` | Account validation failed. | Hesap doğrulaması başarısız. |
| `audit.recorded` | 6 | `resource_id` | Audit trail record. | Denetim izi kaydı. |
| `customer.registered` | 6 | `customer_id` | A customer registered. | Bir müşteri kayıt oldu. |
| `fraud.checked` | 6 | `payment_id` | Fraud assessment result. | Dolandırıcılık değerlendirme sonucu. |
| `fraud.commands` | 6 | `payment_id` | Commands for fraud | fraud komutları |
| `fraud.reviewed` | 6 | `payment_id` | Analyst review decision. | Analist inceleme kararı. |
| `funds.capture_failed` | 6 | `payment_id` | Capture failed. | Tahsil başarısız. |
| `funds.captured` | 6 | `payment_id` | Reservation captured. | Rezervasyon tahsil edildi. |
| `funds.credit_failed` | 6 | `payment_id` | Credit failed. | Alacak kaydı başarısız. |
| `funds.credited` | 6 | `payment_id` | Account credited. | Hesaba alacak kaydedildi. |
| `funds.released` | 6 | `payment_id` | Reservation released. | Rezervasyon serbest bırakıldı. |
| `funds.reservation_failed` | 6 | `payment_id` | Reservation failed. | Rezervasyon başarısız. |
| `funds.reserved` | 6 | `payment_id` | Funds reserved. | Fon rezerve edildi. |
| `ledger.commands` | 6 | `payment_id` | Commands for ledger | ledger komutları |
| `ledger.posted` | 6 | `payment_id` | Balanced entry posted. | Dengeli kayıt deftere işlendi. |
| `ledger.posting_failed` | 6 | `payment_id` | Posting rejected. | Kayıt reddedildi. |
| `notification.requested` | 6 | `customer_id` | Commands for notification | notification komutları |
| `notification.sent` | 6 | `customer_id` | Notification delivered. | Bildirim gönderildi. |
| `payment.cancellation_requested` | 6 | `payment_id` | Cancellation of an in-flight payment requested. | İşlemdeki bir ödemenin iptali istendi. |
| `payment.cancelled` | 6 | `payment_id` | Payment cancelled. | Ödeme iptal edildi. |
| `payment.commands` | 6 | `payment_id` | Commands for payment | payment komutları |
| `payment.completed` | 6 | `payment_id` | Payment completed. | Ödeme tamamlandı. |
| `payment.failed` | 6 | `payment_id` | Payment failed (after compensation). | Ödeme başarısız oldu (telafi sonrası). |
| `payment.rejected` | 6 | `payment_id` | Payment rejected by validation or fraud. | Ödeme doğrulama veya dolandırıcılık kontrolünce reddedildi. |
| `payment.requested` | 6 | `payment_id` | A payment was accepted and must be processed. | Bir ödeme kabul edildi ve işlenmeli. |
| `payment.reversal_requested` | 6 | `payment_id` | Reversal of a completed payment requested. | Tamamlanmış bir ödemenin ters kaydı istendi. |
| `payment.reversed` | 6 | `payment_id` | Payment reversed with compensating entries. | Ödeme telafi kayıtlarıyla ters çevrildi. |
| `payment.status_changed` | 6 | `payment_id` | Any payment status transition. | Herhangi bir ödeme durum geçişi. |
| `payment.validated` | 6 | `payment_id` | Accounts validated (VALIDATING → FRAUD_CHECK). | Hesaplar doğrulandı. |
| `reconciliation.completed` | 6 | `report_id` | Reconciliation run finished. | Mutabakat çalışması tamamlandı. |
| `saga.state_changed` | 6 | `payment_id` | Saga step progressed. | Saga adımı ilerledi. |

Retry / DLQ topics per consumer group / Tüketici grubu başına retry ve DLQ topic'leri:

* `identity-service` → `retry.identity-service`, `dlq.identity-service`
* `account-service` → `retry.account-service`, `dlq.account-service`
* `payment-service` → `retry.payment-service`, `dlq.payment-service`
* `orchestrator-service` → `retry.orchestrator-service`, `dlq.orchestrator-service`
* `ledger-service` → `retry.ledger-service`, `dlq.ledger-service`
* `fraud-service` → `retry.fraud-service`, `dlq.fraud-service`
* `notification-service` → `retry.notification-service`, `dlq.notification-service`
* `reporting-service` → `retry.reporting-service`, `dlq.reporting-service`

## Event types / Olay tipleri

### `account.capture_funds` (v1, command)

* Topic: `account.commands` · Producer: `orchestrator-service` · Registry subject: `finflow.account.capture_funds.v1`
* EN: Capture a reservation (and credit destination).
* TR: Rezervasyonu tahsil et (ve hedefe aktar).

| Field | Type | Required |
|---|---|---|
| `saga_id` | string (uuid) | yes |
| `payment_id` | string (uuid) | yes |
| `step` | SagaStep | yes |
| `operation_id` | string | yes |
| `destination_account_id` | string | null | no |
| `destination_amount` | number | string | null | no |
| `destination_currency` | string | null | no |

<details><summary>JSON Schema</summary>

```json
{
  "$defs": {
    "SagaStep": {
      "enum": [
        "VALIDATE_ACCOUNTS",
        "FRAUD_CHECK",
        "AWAITING_REVIEW",
        "RESERVE_FUNDS",
        "POST_LEDGER",
        "CAPTURE_FUNDS",
        "CREDIT_FUNDS",
        "COMPLETE",
        "RELEASE_FUNDS",
        "POST_REVERSAL",
        "FAIL"
      ],
      "title": "SagaStep",
      "type": "string"
    }
  },
  "properties": {
    "saga_id": {
      "format": "uuid",
      "title": "Saga Id",
      "type": "string"
    },
    "payment_id": {
      "format": "uuid",
      "title": "Payment Id",
      "type": "string"
    },
    "step": {
      "$ref": "#/$defs/SagaStep"
    },
    "operation_id": {
      "title": "Operation Id",
      "type": "string"
    },
    "destination_account_id": {
      "anyOf": [
        {
          "format": "uuid",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination Account Id"
    },
    "destination_amount": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination Amount"
    },
    "destination_currency": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination Currency"
    }
  },
  "required": [
    "saga_id",
    "payment_id",
    "step",
    "operation_id"
  ],
  "title": "CaptureFundsCommand",
  "type": "object"
}
```

</details>

### `account.credit_funds` (v1, command)

* Topic: `account.commands` · Producer: `orchestrator-service` · Registry subject: `finflow.account.credit_funds.v1`
* EN: Credit an account (deposit / reversal).
* TR: Hesaba alacak kaydet.

| Field | Type | Required |
|---|---|---|
| `saga_id` | string (uuid) | yes |
| `payment_id` | string (uuid) | yes |
| `step` | SagaStep | yes |
| `operation_id` | string | yes |
| `account_id` | string (uuid) | yes |
| `amount` | number | string | yes |
| `currency` | string | yes |

<details><summary>JSON Schema</summary>

```json
{
  "$defs": {
    "SagaStep": {
      "enum": [
        "VALIDATE_ACCOUNTS",
        "FRAUD_CHECK",
        "AWAITING_REVIEW",
        "RESERVE_FUNDS",
        "POST_LEDGER",
        "CAPTURE_FUNDS",
        "CREDIT_FUNDS",
        "COMPLETE",
        "RELEASE_FUNDS",
        "POST_REVERSAL",
        "FAIL"
      ],
      "title": "SagaStep",
      "type": "string"
    }
  },
  "properties": {
    "saga_id": {
      "format": "uuid",
      "title": "Saga Id",
      "type": "string"
    },
    "payment_id": {
      "format": "uuid",
      "title": "Payment Id",
      "type": "string"
    },
    "step": {
      "$ref": "#/$defs/SagaStep"
    },
    "operation_id": {
      "title": "Operation Id",
      "type": "string"
    },
    "account_id": {
      "format": "uuid",
      "title": "Account Id",
      "type": "string"
    },
    "amount": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "string"
        }
      ],
      "title": "Amount"
    },
    "currency": {
      "title": "Currency",
      "type": "string"
    }
  },
  "required": [
    "saga_id",
    "payment_id",
    "step",
    "operation_id",
    "account_id",
    "amount",
    "currency"
  ],
  "title": "CreditFundsCommand",
  "type": "object"
}
```

</details>

### `account.release_funds` (v1, command)

* Topic: `account.commands` · Producer: `orchestrator-service` · Registry subject: `finflow.account.release_funds.v1`
* EN: Release a reservation.
* TR: Rezervasyonu serbest bırak.

| Field | Type | Required |
|---|---|---|
| `saga_id` | string (uuid) | yes |
| `payment_id` | string (uuid) | yes |
| `step` | SagaStep | yes |
| `operation_id` | string | yes |
| `reason` | string | null | no |

<details><summary>JSON Schema</summary>

```json
{
  "$defs": {
    "SagaStep": {
      "enum": [
        "VALIDATE_ACCOUNTS",
        "FRAUD_CHECK",
        "AWAITING_REVIEW",
        "RESERVE_FUNDS",
        "POST_LEDGER",
        "CAPTURE_FUNDS",
        "CREDIT_FUNDS",
        "COMPLETE",
        "RELEASE_FUNDS",
        "POST_REVERSAL",
        "FAIL"
      ],
      "title": "SagaStep",
      "type": "string"
    }
  },
  "properties": {
    "saga_id": {
      "format": "uuid",
      "title": "Saga Id",
      "type": "string"
    },
    "payment_id": {
      "format": "uuid",
      "title": "Payment Id",
      "type": "string"
    },
    "step": {
      "$ref": "#/$defs/SagaStep"
    },
    "operation_id": {
      "title": "Operation Id",
      "type": "string"
    },
    "reason": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Reason"
    }
  },
  "required": [
    "saga_id",
    "payment_id",
    "step",
    "operation_id"
  ],
  "title": "ReleaseFundsCommand",
  "type": "object"
}
```

</details>

### `account.reserve_funds` (v1, command)

* Topic: `account.commands` · Producer: `orchestrator-service` · Registry subject: `finflow.account.reserve_funds.v1`
* EN: Reserve funds on an account.
* TR: Hesapta fon rezerve et.

| Field | Type | Required |
|---|---|---|
| `saga_id` | string (uuid) | yes |
| `payment_id` | string (uuid) | yes |
| `step` | SagaStep | yes |
| `operation_id` | string | yes |
| `account_id` | string (uuid) | yes |
| `amount` | number | string | yes |
| `currency` | string | yes |
| `expires_at` | string | null | no |

<details><summary>JSON Schema</summary>

```json
{
  "$defs": {
    "SagaStep": {
      "enum": [
        "VALIDATE_ACCOUNTS",
        "FRAUD_CHECK",
        "AWAITING_REVIEW",
        "RESERVE_FUNDS",
        "POST_LEDGER",
        "CAPTURE_FUNDS",
        "CREDIT_FUNDS",
        "COMPLETE",
        "RELEASE_FUNDS",
        "POST_REVERSAL",
        "FAIL"
      ],
      "title": "SagaStep",
      "type": "string"
    }
  },
  "properties": {
    "saga_id": {
      "format": "uuid",
      "title": "Saga Id",
      "type": "string"
    },
    "payment_id": {
      "format": "uuid",
      "title": "Payment Id",
      "type": "string"
    },
    "step": {
      "$ref": "#/$defs/SagaStep"
    },
    "operation_id": {
      "title": "Operation Id",
      "type": "string"
    },
    "account_id": {
      "format": "uuid",
      "title": "Account Id",
      "type": "string"
    },
    "amount": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "string"
        }
      ],
      "title": "Amount"
    },
    "currency": {
      "title": "Currency",
      "type": "string"
    },
    "expires_at": {
      "anyOf": [
        {
          "format": "date-time",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Expires At"
    }
  },
  "required": [
    "saga_id",
    "payment_id",
    "step",
    "operation_id",
    "account_id",
    "amount",
    "currency"
  ],
  "title": "ReserveFundsCommand",
  "type": "object"
}
```

</details>

### `account.validate_payment` (v1, command)

* Topic: `account.commands` · Producer: `orchestrator-service` · Registry subject: `finflow.account.validate_payment.v1`
* EN: Validate source/destination accounts.
* TR: Kaynak/hedef hesapları doğrula.

| Field | Type | Required |
|---|---|---|
| `saga_id` | string (uuid) | yes |
| `payment_id` | string (uuid) | yes |
| `step` | SagaStep | yes |
| `payment_type` | PaymentType | yes |
| `initiator_id` | string (uuid) | yes |
| `source_account_id` | string | null | no |
| `destination_account_id` | string | null | no |
| `amount` | number | string | yes |
| `currency` | string | yes |
| `destination_currency` | string | null | no |

<details><summary>JSON Schema</summary>

```json
{
  "$defs": {
    "PaymentType": {
      "enum": [
        "TRANSFER",
        "WALLET_TRANSFER",
        "DEPOSIT",
        "WITHDRAWAL",
        "REFUND"
      ],
      "title": "PaymentType",
      "type": "string"
    },
    "SagaStep": {
      "enum": [
        "VALIDATE_ACCOUNTS",
        "FRAUD_CHECK",
        "AWAITING_REVIEW",
        "RESERVE_FUNDS",
        "POST_LEDGER",
        "CAPTURE_FUNDS",
        "CREDIT_FUNDS",
        "COMPLETE",
        "RELEASE_FUNDS",
        "POST_REVERSAL",
        "FAIL"
      ],
      "title": "SagaStep",
      "type": "string"
    }
  },
  "properties": {
    "saga_id": {
      "format": "uuid",
      "title": "Saga Id",
      "type": "string"
    },
    "payment_id": {
      "format": "uuid",
      "title": "Payment Id",
      "type": "string"
    },
    "step": {
      "$ref": "#/$defs/SagaStep"
    },
    "payment_type": {
      "$ref": "#/$defs/PaymentType"
    },
    "initiator_id": {
      "format": "uuid",
      "title": "Initiator Id",
      "type": "string"
    },
    "source_account_id": {
      "anyOf": [
        {
          "format": "uuid",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Source Account Id"
    },
    "destination_account_id": {
      "anyOf": [
        {
          "format": "uuid",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination Account Id"
    },
    "amount": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "string"
        }
      ],
      "title": "Amount"
    },
    "currency": {
      "title": "Currency",
      "type": "string"
    },
    "destination_currency": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination Currency"
    }
  },
  "required": [
    "saga_id",
    "payment_id",
    "step",
    "payment_type",
    "initiator_id",
    "amount",
    "currency"
  ],
  "title": "ValidatePaymentCommand",
  "type": "object"
}
```

</details>

### `fraud.evaluate_payment` (v1, command)

* Topic: `fraud.commands` · Producer: `orchestrator-service` · Registry subject: `finflow.fraud.evaluate_payment.v1`
* EN: Evaluate fraud risk.
* TR: Dolandırıcılık riskini değerlendir.

| Field | Type | Required |
|---|---|---|
| `saga_id` | string (uuid) | yes |
| `payment_id` | string (uuid) | yes |
| `step` | SagaStep | yes |
| `payment_type` | PaymentType | yes |
| `initiator_id` | string (uuid) | yes |
| `source_account_id` | string | null | no |
| `destination_account_id` | string | null | no |
| `amount` | number | string | yes |
| `currency` | string | yes |
| `requested_at` | string (date-time) | yes |

<details><summary>JSON Schema</summary>

```json
{
  "$defs": {
    "PaymentType": {
      "enum": [
        "TRANSFER",
        "WALLET_TRANSFER",
        "DEPOSIT",
        "WITHDRAWAL",
        "REFUND"
      ],
      "title": "PaymentType",
      "type": "string"
    },
    "SagaStep": {
      "enum": [
        "VALIDATE_ACCOUNTS",
        "FRAUD_CHECK",
        "AWAITING_REVIEW",
        "RESERVE_FUNDS",
        "POST_LEDGER",
        "CAPTURE_FUNDS",
        "CREDIT_FUNDS",
        "COMPLETE",
        "RELEASE_FUNDS",
        "POST_REVERSAL",
        "FAIL"
      ],
      "title": "SagaStep",
      "type": "string"
    }
  },
  "properties": {
    "saga_id": {
      "format": "uuid",
      "title": "Saga Id",
      "type": "string"
    },
    "payment_id": {
      "format": "uuid",
      "title": "Payment Id",
      "type": "string"
    },
    "step": {
      "$ref": "#/$defs/SagaStep"
    },
    "payment_type": {
      "$ref": "#/$defs/PaymentType"
    },
    "initiator_id": {
      "format": "uuid",
      "title": "Initiator Id",
      "type": "string"
    },
    "source_account_id": {
      "anyOf": [
        {
          "format": "uuid",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Source Account Id"
    },
    "destination_account_id": {
      "anyOf": [
        {
          "format": "uuid",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination Account Id"
    },
    "amount": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "string"
        }
      ],
      "title": "Amount"
    },
    "currency": {
      "title": "Currency",
      "type": "string"
    },
    "requested_at": {
      "format": "date-time",
      "title": "Requested At",
      "type": "string"
    }
  },
  "required": [
    "saga_id",
    "payment_id",
    "step",
    "payment_type",
    "initiator_id",
    "amount",
    "currency",
    "requested_at"
  ],
  "title": "EvaluatePaymentCommand",
  "type": "object"
}
```

</details>

### `ledger.post_entry` (v1, command)

* Topic: `ledger.commands` · Producer: `orchestrator-service` · Registry subject: `finflow.ledger.post_entry.v1`
* EN: Post a balanced journal entry.
* TR: Dengeli yevmiye kaydı oluştur.

| Field | Type | Required |
|---|---|---|
| `saga_id` | string (uuid) | yes |
| `payment_id` | string (uuid) | yes |
| `step` | SagaStep | yes |
| `reference` | string | yes |
| `entry_type` | EntryType | yes |
| `currency` | string | yes |
| `description` | string | null | no |
| `lines` | array | yes |

<details><summary>JSON Schema</summary>

```json
{
  "$defs": {
    "Direction": {
      "enum": [
        "DEBIT",
        "CREDIT"
      ],
      "title": "Direction",
      "type": "string"
    },
    "EntryType": {
      "enum": [
        "TRANSFER",
        "DEPOSIT",
        "WITHDRAWAL",
        "REFUND",
        "REVERSAL",
        "FX_REVALUATION"
      ],
      "title": "EntryType",
      "type": "string"
    },
    "LedgerLine": {
      "properties": {
        "account_ref": {
          "title": "Account Ref",
          "type": "string"
        },
        "direction": {
          "$ref": "#/$defs/Direction"
        },
        "amount": {
          "anyOf": [
            {
              "type": "number"
            },
            {
              "type": "string"
            }
          ],
          "title": "Amount"
        },
        "currency": {
          "anyOf": [
            {
              "type": "string"
            },
            {
              "type": "null"
            }
          ],
          "default": null,
          "title": "Currency"
        }
      },
      "required": [
        "account_ref",
        "direction",
        "amount"
      ],
      "title": "LedgerLine",
      "type": "object"
    },
    "SagaStep": {
      "enum": [
        "VALIDATE_ACCOUNTS",
        "FRAUD_CHECK",
        "AWAITING_REVIEW",
        "RESERVE_FUNDS",
        "POST_LEDGER",
        "CAPTURE_FUNDS",
        "CREDIT_FUNDS",
        "COMPLETE",
        "RELEASE_FUNDS",
        "POST_REVERSAL",
        "FAIL"
      ],
      "title": "SagaStep",
      "type": "string"
    }
  },
  "properties": {
    "saga_id": {
      "format": "uuid",
      "title": "Saga Id",
      "type": "string"
    },
    "payment_id": {
      "format": "uuid",
      "title": "Payment Id",
      "type": "string"
    },
    "step": {
      "$ref": "#/$defs/SagaStep"
    },
    "reference": {
      "title": "Reference",
      "type": "string"
    },
    "entry_type": {
      "$ref": "#/$defs/EntryType"
    },
    "currency": {
      "title": "Currency",
      "type": "string"
    },
    "description": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Description"
    },
    "lines": {
      "items": {
        "$ref": "#/$defs/LedgerLine"
      },
      "minItems": 2,
      "title": "Lines",
      "type": "array"
    }
  },
  "required": [
    "saga_id",
    "payment_id",
    "step",
    "reference",
    "entry_type",
    "currency",
    "lines"
  ],
  "title": "PostLedgerEntryCommand",
  "type": "object"
}
```

</details>

### `ledger.post_reversal` (v1, command)

* Topic: `ledger.commands` · Producer: `orchestrator-service` · Registry subject: `finflow.ledger.post_reversal.v1`
* EN: Post a compensating reversal entry.
* TR: Telafi edici ters kayıt oluştur.

| Field | Type | Required |
|---|---|---|
| `saga_id` | string (uuid) | yes |
| `payment_id` | string (uuid) | yes |
| `step` | SagaStep | yes |
| `reference` | string | yes |
| `original_reference` | string | yes |
| `reason` | string | null | no |

<details><summary>JSON Schema</summary>

```json
{
  "$defs": {
    "SagaStep": {
      "enum": [
        "VALIDATE_ACCOUNTS",
        "FRAUD_CHECK",
        "AWAITING_REVIEW",
        "RESERVE_FUNDS",
        "POST_LEDGER",
        "CAPTURE_FUNDS",
        "CREDIT_FUNDS",
        "COMPLETE",
        "RELEASE_FUNDS",
        "POST_REVERSAL",
        "FAIL"
      ],
      "title": "SagaStep",
      "type": "string"
    }
  },
  "properties": {
    "saga_id": {
      "format": "uuid",
      "title": "Saga Id",
      "type": "string"
    },
    "payment_id": {
      "format": "uuid",
      "title": "Payment Id",
      "type": "string"
    },
    "step": {
      "$ref": "#/$defs/SagaStep"
    },
    "reference": {
      "title": "Reference",
      "type": "string"
    },
    "original_reference": {
      "title": "Original Reference",
      "type": "string"
    },
    "reason": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Reason"
    }
  },
  "required": [
    "saga_id",
    "payment_id",
    "step",
    "reference",
    "original_reference"
  ],
  "title": "PostLedgerReversalCommand",
  "type": "object"
}
```

</details>

### `notification.requested` (v1, command)

* Topic: `notification.requested` · Producer: `orchestrator-service` · Registry subject: `finflow.notification.requested.v1`
* EN: Send a customer notification.
* TR: Müşteri bildirimi gönder.

| Field | Type | Required |
|---|---|---|
| `customer_id` | string (uuid) | yes |
| `template` | string | yes |
| `payment_id` | string | null | no |
| `channels` | array | no |
| `params` | object | no |

<details><summary>JSON Schema</summary>

```json
{
  "properties": {
    "customer_id": {
      "format": "uuid",
      "title": "Customer Id",
      "type": "string"
    },
    "template": {
      "title": "Template",
      "type": "string"
    },
    "payment_id": {
      "anyOf": [
        {
          "format": "uuid",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Payment Id"
    },
    "channels": {
      "items": {
        "type": "string"
      },
      "title": "Channels",
      "type": "array"
    },
    "params": {
      "additionalProperties": true,
      "title": "Params",
      "type": "object"
    }
  },
  "required": [
    "customer_id",
    "template"
  ],
  "title": "NotificationRequested",
  "type": "object"
}
```

</details>

### `payment.transition_status` (v1, command)

* Topic: `payment.commands` · Producer: `orchestrator-service` · Registry subject: `finflow.payment.transition_status.v1`
* EN: Move a payment to a new status.
* TR: Ödemeyi yeni duruma taşı.

| Field | Type | Required |
|---|---|---|
| `saga_id` | string (uuid) | yes |
| `payment_id` | string (uuid) | yes |
| `to_status` | PaymentStatus | yes |
| `step` | SagaStep | null | no |
| `reason_code` | string | null | no |
| `reason` | string | null | no |
| `ledger_reference` | string | null | no |

<details><summary>JSON Schema</summary>

```json
{
  "$defs": {
    "PaymentStatus": {
      "enum": [
        "CREATED",
        "VALIDATING",
        "FRAUD_CHECK",
        "FUNDS_RESERVED",
        "PROCESSING",
        "COMPLETED",
        "FAILED",
        "REVERSING",
        "REVERSED",
        "CANCELLED"
      ],
      "title": "PaymentStatus",
      "type": "string"
    },
    "SagaStep": {
      "enum": [
        "VALIDATE_ACCOUNTS",
        "FRAUD_CHECK",
        "AWAITING_REVIEW",
        "RESERVE_FUNDS",
        "POST_LEDGER",
        "CAPTURE_FUNDS",
        "CREDIT_FUNDS",
        "COMPLETE",
        "RELEASE_FUNDS",
        "POST_REVERSAL",
        "FAIL"
      ],
      "title": "SagaStep",
      "type": "string"
    }
  },
  "properties": {
    "saga_id": {
      "format": "uuid",
      "title": "Saga Id",
      "type": "string"
    },
    "payment_id": {
      "format": "uuid",
      "title": "Payment Id",
      "type": "string"
    },
    "to_status": {
      "$ref": "#/$defs/PaymentStatus"
    },
    "step": {
      "anyOf": [
        {
          "$ref": "#/$defs/SagaStep"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "reason_code": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Reason Code"
    },
    "reason": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Reason"
    },
    "ledger_reference": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Ledger Reference"
    }
  },
  "required": [
    "saga_id",
    "payment_id",
    "to_status"
  ],
  "title": "TransitionPaymentStatusCommand",
  "type": "object"
}
```

</details>

### `account.created` (v1, event)

* Topic: `account.created` · Producer: `account-service` · Registry subject: `finflow.account.created.v1`
* EN: A bank account or wallet was opened.
* TR: Bir banka hesabı veya cüzdan açıldı.

| Field | Type | Required |
|---|---|---|
| `account_id` | string (uuid) | yes |
| `customer_id` | string (uuid) | yes |
| `account_number` | string | yes |
| `account_type` | AccountType | yes |
| `currency` | string | yes |
| `overdraft_limit` | number | string | no |
| `status` | AccountStatus | no |
| `created_at` | string (date-time) | yes |
| `tenant` | string | no |

<details><summary>JSON Schema</summary>

```json
{
  "$defs": {
    "AccountStatus": {
      "enum": [
        "ACTIVE",
        "FROZEN",
        "CLOSED"
      ],
      "title": "AccountStatus",
      "type": "string"
    },
    "AccountType": {
      "enum": [
        "CHECKING",
        "SAVINGS",
        "WALLET"
      ],
      "title": "AccountType",
      "type": "string"
    }
  },
  "properties": {
    "account_id": {
      "format": "uuid",
      "title": "Account Id",
      "type": "string"
    },
    "customer_id": {
      "format": "uuid",
      "title": "Customer Id",
      "type": "string"
    },
    "account_number": {
      "title": "Account Number",
      "type": "string"
    },
    "account_type": {
      "$ref": "#/$defs/AccountType"
    },
    "currency": {
      "title": "Currency",
      "type": "string"
    },
    "overdraft_limit": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "string"
        }
      ],
      "default": "0",
      "title": "Overdraft Limit"
    },
    "status": {
      "$ref": "#/$defs/AccountStatus",
      "default": "ACTIVE"
    },
    "created_at": {
      "format": "date-time",
      "title": "Created At",
      "type": "string"
    },
    "tenant": {
      "default": "finflow",
      "maxLength": 32,
      "minLength": 1,
      "pattern": "^[a-z][a-z0-9-]*$",
      "title": "Tenant",
      "type": "string"
    }
  },
  "required": [
    "account_id",
    "customer_id",
    "account_number",
    "account_type",
    "currency",
    "created_at"
  ],
  "title": "AccountCreated",
  "type": "object"
}
```

</details>

### `account.status_changed` (v1, event)

* Topic: `account.status_changed` · Producer: `account-service` · Registry subject: `finflow.account.status_changed.v1`
* EN: Account frozen, unfrozen or closed.
* TR: Hesap donduruldu, çözüldü veya kapatıldı.

| Field | Type | Required |
|---|---|---|
| `account_id` | string (uuid) | yes |
| `customer_id` | string (uuid) | yes |
| `from_status` | AccountStatus | yes |
| `to_status` | AccountStatus | yes |
| `reason` | string | null | no |
| `changed_by` | string | null | no |
| `changed_at` | string (date-time) | yes |

<details><summary>JSON Schema</summary>

```json
{
  "$defs": {
    "AccountStatus": {
      "enum": [
        "ACTIVE",
        "FROZEN",
        "CLOSED"
      ],
      "title": "AccountStatus",
      "type": "string"
    }
  },
  "properties": {
    "account_id": {
      "format": "uuid",
      "title": "Account Id",
      "type": "string"
    },
    "customer_id": {
      "format": "uuid",
      "title": "Customer Id",
      "type": "string"
    },
    "from_status": {
      "$ref": "#/$defs/AccountStatus"
    },
    "to_status": {
      "$ref": "#/$defs/AccountStatus"
    },
    "reason": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Reason"
    },
    "changed_by": {
      "anyOf": [
        {
          "format": "uuid",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Changed By"
    },
    "changed_at": {
      "format": "date-time",
      "title": "Changed At",
      "type": "string"
    }
  },
  "required": [
    "account_id",
    "customer_id",
    "from_status",
    "to_status",
    "changed_at"
  ],
  "title": "AccountStatusChanged",
  "type": "object"
}
```

</details>

### `account.validated` (v1, event)

* Topic: `account.validated` · Producer: `account-service` · Registry subject: `finflow.account.validated.v1`
* EN: Accounts are valid for the payment.
* TR: Hesaplar ödeme için geçerli.

| Field | Type | Required |
|---|---|---|
| `saga_id` | string (uuid) | yes |
| `payment_id` | string (uuid) | yes |
| `step` | SagaStep | yes |
| `source` | AccountSnapshot | null | no |
| `destination` | AccountSnapshot | null | no |

<details><summary>JSON Schema</summary>

```json
{
  "$defs": {
    "AccountSnapshot": {
      "properties": {
        "account_id": {
          "format": "uuid",
          "title": "Account Id",
          "type": "string"
        },
        "customer_id": {
          "format": "uuid",
          "title": "Customer Id",
          "type": "string"
        },
        "currency": {
          "title": "Currency",
          "type": "string"
        },
        "status": {
          "$ref": "#/$defs/AccountStatus"
        },
        "account_type": {
          "$ref": "#/$defs/AccountType"
        }
      },
      "required": [
        "account_id",
        "customer_id",
        "currency",
        "status",
        "account_type"
      ],
      "title": "AccountSnapshot",
      "type": "object"
    },
    "AccountStatus": {
      "enum": [
        "ACTIVE",
        "FROZEN",
        "CLOSED"
      ],
      "title": "AccountStatus",
      "type": "string"
    },
    "AccountType": {
      "enum": [
        "CHECKING",
        "SAVINGS",
        "WALLET"
      ],
      "title": "AccountType",
      "type": "string"
    },
    "SagaStep": {
      "enum": [
        "VALIDATE_ACCOUNTS",
        "FRAUD_CHECK",
        "AWAITING_REVIEW",
        "RESERVE_FUNDS",
        "POST_LEDGER",
        "CAPTURE_FUNDS",
        "CREDIT_FUNDS",
        "COMPLETE",
        "RELEASE_FUNDS",
        "POST_REVERSAL",
        "FAIL"
      ],
      "title": "SagaStep",
      "type": "string"
    }
  },
  "properties": {
    "saga_id": {
      "format": "uuid",
      "title": "Saga Id",
      "type": "string"
    },
    "payment_id": {
      "format": "uuid",
      "title": "Payment Id",
      "type": "string"
    },
    "step": {
      "$ref": "#/$defs/SagaStep"
    },
    "source": {
      "anyOf": [
        {
          "$ref": "#/$defs/AccountSnapshot"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "destination": {
      "anyOf": [
        {
          "$ref": "#/$defs/AccountSnapshot"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    }
  },
  "required": [
    "saga_id",
    "payment_id",
    "step"
  ],
  "title": "AccountsValidated",
  "type": "object"
}
```

</details>

### `account.validation_failed` (v1, event)

* Topic: `account.validation_failed` · Producer: `account-service` · Registry subject: `finflow.account.validation_failed.v1`
* EN: Account validation failed.
* TR: Hesap doğrulaması başarısız.

| Field | Type | Required |
|---|---|---|
| `saga_id` | string (uuid) | yes |
| `payment_id` | string (uuid) | yes |
| `step` | SagaStep | yes |
| `reason_code` | string | yes |
| `reason` | string | yes |

<details><summary>JSON Schema</summary>

```json
{
  "$defs": {
    "SagaStep": {
      "enum": [
        "VALIDATE_ACCOUNTS",
        "FRAUD_CHECK",
        "AWAITING_REVIEW",
        "RESERVE_FUNDS",
        "POST_LEDGER",
        "CAPTURE_FUNDS",
        "CREDIT_FUNDS",
        "COMPLETE",
        "RELEASE_FUNDS",
        "POST_REVERSAL",
        "FAIL"
      ],
      "title": "SagaStep",
      "type": "string"
    }
  },
  "properties": {
    "saga_id": {
      "format": "uuid",
      "title": "Saga Id",
      "type": "string"
    },
    "payment_id": {
      "format": "uuid",
      "title": "Payment Id",
      "type": "string"
    },
    "step": {
      "$ref": "#/$defs/SagaStep"
    },
    "reason_code": {
      "title": "Reason Code",
      "type": "string"
    },
    "reason": {
      "title": "Reason",
      "type": "string"
    }
  },
  "required": [
    "saga_id",
    "payment_id",
    "step",
    "reason_code",
    "reason"
  ],
  "title": "AccountValidationFailed",
  "type": "object"
}
```

</details>

### `audit.recorded` (v1, event)

* Topic: `audit.recorded` · Producer: `*` · Registry subject: `finflow.audit.recorded.v1`
* EN: Audit trail record.
* TR: Denetim izi kaydı.

| Field | Type | Required |
|---|---|---|
| `audit_id` | string (uuid) | yes |
| `service` | string | yes |
| `actor_id` | string | null | no |
| `actor_role` | string | null | no |
| `action` | string | yes |
| `resource_type` | string | yes |
| `resource_id` | string | null | no |
| `outcome` | AuditOutcome | no |
| `ip` | string | null | no |
| `details` | object | no |
| `occurred_at` | string (date-time) | yes |

<details><summary>JSON Schema</summary>

```json
{
  "$defs": {
    "AuditOutcome": {
      "enum": [
        "SUCCESS",
        "DENIED",
        "FAILURE"
      ],
      "title": "AuditOutcome",
      "type": "string"
    }
  },
  "properties": {
    "audit_id": {
      "format": "uuid",
      "title": "Audit Id",
      "type": "string"
    },
    "service": {
      "title": "Service",
      "type": "string"
    },
    "actor_id": {
      "anyOf": [
        {
          "format": "uuid",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Actor Id"
    },
    "actor_role": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Actor Role"
    },
    "action": {
      "title": "Action",
      "type": "string"
    },
    "resource_type": {
      "title": "Resource Type",
      "type": "string"
    },
    "resource_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Resource Id"
    },
    "outcome": {
      "$ref": "#/$defs/AuditOutcome",
      "default": "SUCCESS"
    },
    "ip": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Ip"
    },
    "details": {
      "additionalProperties": true,
      "title": "Details",
      "type": "object"
    },
    "occurred_at": {
      "format": "date-time",
      "title": "Occurred At",
      "type": "string"
    }
  },
  "required": [
    "audit_id",
    "service",
    "action",
    "resource_type",
    "occurred_at"
  ],
  "title": "AuditRecorded",
  "type": "object"
}
```

</details>

### `customer.registered` (v1, event)

* Topic: `customer.registered` · Producer: `identity-service` · Registry subject: `finflow.customer.registered.v1`
* EN: A customer registered.
* TR: Bir müşteri kayıt oldu.

| Field | Type | Required |
|---|---|---|
| `customer_id` | string (uuid) | yes |
| `role` | Role | no |
| `registered_at` | string (date-time) | yes |

<details><summary>JSON Schema</summary>

```json
{
  "$defs": {
    "Role": {
      "enum": [
        "CUSTOMER",
        "OPERATOR",
        "FRAUD_ANALYST",
        "AUDITOR",
        "ADMIN"
      ],
      "title": "Role",
      "type": "string"
    }
  },
  "properties": {
    "customer_id": {
      "format": "uuid",
      "title": "Customer Id",
      "type": "string"
    },
    "role": {
      "$ref": "#/$defs/Role",
      "default": "CUSTOMER"
    },
    "registered_at": {
      "format": "date-time",
      "title": "Registered At",
      "type": "string"
    }
  },
  "required": [
    "customer_id",
    "registered_at"
  ],
  "title": "CustomerRegistered",
  "type": "object"
}
```

</details>

### `fraud.checked` (v1, event)

* Topic: `fraud.checked` · Producer: `fraud-service` · Registry subject: `finflow.fraud.checked.v1`
* EN: Fraud assessment result.
* TR: Dolandırıcılık değerlendirme sonucu.

| Field | Type | Required |
|---|---|---|
| `saga_id` | string (uuid) | yes |
| `payment_id` | string (uuid) | yes |
| `step` | SagaStep | yes |
| `assessment_id` | string (uuid) | yes |
| `risk_score` | integer | yes |
| `risk_level` | RiskLevel | yes |
| `decision` | FraudDecision | yes |
| `anomaly_score` | number | null | no |
| `model_version` | string | null | no |
| `rule_hits` | array | no |
| `alert_id` | string | null | no |

<details><summary>JSON Schema</summary>

```json
{
  "$defs": {
    "FraudDecision": {
      "enum": [
        "APPROVE",
        "REVIEW",
        "REJECT"
      ],
      "title": "FraudDecision",
      "type": "string"
    },
    "RiskLevel": {
      "enum": [
        "LOW",
        "MEDIUM",
        "HIGH",
        "CRITICAL"
      ],
      "title": "RiskLevel",
      "type": "string"
    },
    "RuleHit": {
      "properties": {
        "rule": {
          "title": "Rule",
          "type": "string"
        },
        "score": {
          "title": "Score",
          "type": "integer"
        },
        "description": {
          "title": "Description",
          "type": "string"
        },
        "description_tr": {
          "anyOf": [
            {
              "type": "string"
            },
            {
              "type": "null"
            }
          ],
          "default": null,
          "title": "Description Tr"
        },
        "details": {
          "additionalProperties": true,
          "title": "Details",
          "type": "object"
        }
      },
      "required": [
        "rule",
        "score",
        "description"
      ],
      "title": "RuleHit",
      "type": "object"
    },
    "SagaStep": {
      "enum": [
        "VALIDATE_ACCOUNTS",
        "FRAUD_CHECK",
        "AWAITING_REVIEW",
        "RESERVE_FUNDS",
        "POST_LEDGER",
        "CAPTURE_FUNDS",
        "CREDIT_FUNDS",
        "COMPLETE",
        "RELEASE_FUNDS",
        "POST_REVERSAL",
        "FAIL"
      ],
      "title": "SagaStep",
      "type": "string"
    }
  },
  "properties": {
    "saga_id": {
      "format": "uuid",
      "title": "Saga Id",
      "type": "string"
    },
    "payment_id": {
      "format": "uuid",
      "title": "Payment Id",
      "type": "string"
    },
    "step": {
      "$ref": "#/$defs/SagaStep"
    },
    "assessment_id": {
      "format": "uuid",
      "title": "Assessment Id",
      "type": "string"
    },
    "risk_score": {
      "maximum": 100,
      "minimum": 0,
      "title": "Risk Score",
      "type": "integer"
    },
    "risk_level": {
      "$ref": "#/$defs/RiskLevel"
    },
    "decision": {
      "$ref": "#/$defs/FraudDecision"
    },
    "anomaly_score": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Anomaly Score"
    },
    "model_version": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Model Version"
    },
    "rule_hits": {
      "items": {
        "$ref": "#/$defs/RuleHit"
      },
      "title": "Rule Hits",
      "type": "array"
    },
    "alert_id": {
      "anyOf": [
        {
          "format": "uuid",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Alert Id"
    }
  },
  "required": [
    "saga_id",
    "payment_id",
    "step",
    "assessment_id",
    "risk_score",
    "risk_level",
    "decision"
  ],
  "title": "FraudChecked",
  "type": "object"
}
```

</details>

### `fraud.reviewed` (v1, event)

* Topic: `fraud.reviewed` · Producer: `fraud-service` · Registry subject: `finflow.fraud.reviewed.v1`
* EN: Analyst review decision.
* TR: Analist inceleme kararı.

| Field | Type | Required |
|---|---|---|
| `payment_id` | string (uuid) | yes |
| `alert_id` | string (uuid) | yes |
| `saga_id` | string | null | no |
| `decision` | ReviewDecision | yes |
| `reviewer_id` | string (uuid) | yes |
| `notes` | string | null | no |
| `reviewed_at` | string (date-time) | yes |

<details><summary>JSON Schema</summary>

```json
{
  "$defs": {
    "ReviewDecision": {
      "enum": [
        "APPROVE",
        "REJECT"
      ],
      "title": "ReviewDecision",
      "type": "string"
    }
  },
  "properties": {
    "payment_id": {
      "format": "uuid",
      "title": "Payment Id",
      "type": "string"
    },
    "alert_id": {
      "format": "uuid",
      "title": "Alert Id",
      "type": "string"
    },
    "saga_id": {
      "anyOf": [
        {
          "format": "uuid",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Saga Id"
    },
    "decision": {
      "$ref": "#/$defs/ReviewDecision"
    },
    "reviewer_id": {
      "format": "uuid",
      "title": "Reviewer Id",
      "type": "string"
    },
    "notes": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Notes"
    },
    "reviewed_at": {
      "format": "date-time",
      "title": "Reviewed At",
      "type": "string"
    }
  },
  "required": [
    "payment_id",
    "alert_id",
    "decision",
    "reviewer_id",
    "reviewed_at"
  ],
  "title": "FraudReviewed",
  "type": "object"
}
```

</details>

### `funds.capture_failed` (v1, event)

* Topic: `funds.capture_failed` · Producer: `account-service` · Registry subject: `finflow.funds.capture_failed.v1`
* EN: Capture failed.
* TR: Tahsil başarısız.

| Field | Type | Required |
|---|---|---|
| `saga_id` | string (uuid) | yes |
| `payment_id` | string (uuid) | yes |
| `step` | SagaStep | yes |
| `reason_code` | string | yes |
| `reason` | string | yes |
| `operation_id` | string | yes |

<details><summary>JSON Schema</summary>

```json
{
  "$defs": {
    "SagaStep": {
      "enum": [
        "VALIDATE_ACCOUNTS",
        "FRAUD_CHECK",
        "AWAITING_REVIEW",
        "RESERVE_FUNDS",
        "POST_LEDGER",
        "CAPTURE_FUNDS",
        "CREDIT_FUNDS",
        "COMPLETE",
        "RELEASE_FUNDS",
        "POST_REVERSAL",
        "FAIL"
      ],
      "title": "SagaStep",
      "type": "string"
    }
  },
  "properties": {
    "saga_id": {
      "format": "uuid",
      "title": "Saga Id",
      "type": "string"
    },
    "payment_id": {
      "format": "uuid",
      "title": "Payment Id",
      "type": "string"
    },
    "step": {
      "$ref": "#/$defs/SagaStep"
    },
    "reason_code": {
      "title": "Reason Code",
      "type": "string"
    },
    "reason": {
      "title": "Reason",
      "type": "string"
    },
    "operation_id": {
      "title": "Operation Id",
      "type": "string"
    }
  },
  "required": [
    "saga_id",
    "payment_id",
    "step",
    "reason_code",
    "reason",
    "operation_id"
  ],
  "title": "FundsCaptureFailed",
  "type": "object"
}
```

</details>

### `funds.captured` (v1, event)

* Topic: `funds.captured` · Producer: `account-service` · Registry subject: `finflow.funds.captured.v1`
* EN: Reservation captured.
* TR: Rezervasyon tahsil edildi.

| Field | Type | Required |
|---|---|---|
| `saga_id` | string (uuid) | yes |
| `payment_id` | string (uuid) | yes |
| `step` | SagaStep | yes |
| `operation_id` | string | yes |
| `source_account_id` | string (uuid) | yes |
| `destination_account_id` | string | null | no |
| `amount` | number | string | yes |
| `currency` | string | yes |
| `destination_amount` | number | string | null | no |
| `destination_currency` | string | null | no |

<details><summary>JSON Schema</summary>

```json
{
  "$defs": {
    "SagaStep": {
      "enum": [
        "VALIDATE_ACCOUNTS",
        "FRAUD_CHECK",
        "AWAITING_REVIEW",
        "RESERVE_FUNDS",
        "POST_LEDGER",
        "CAPTURE_FUNDS",
        "CREDIT_FUNDS",
        "COMPLETE",
        "RELEASE_FUNDS",
        "POST_REVERSAL",
        "FAIL"
      ],
      "title": "SagaStep",
      "type": "string"
    }
  },
  "properties": {
    "saga_id": {
      "format": "uuid",
      "title": "Saga Id",
      "type": "string"
    },
    "payment_id": {
      "format": "uuid",
      "title": "Payment Id",
      "type": "string"
    },
    "step": {
      "$ref": "#/$defs/SagaStep"
    },
    "operation_id": {
      "title": "Operation Id",
      "type": "string"
    },
    "source_account_id": {
      "format": "uuid",
      "title": "Source Account Id",
      "type": "string"
    },
    "destination_account_id": {
      "anyOf": [
        {
          "format": "uuid",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination Account Id"
    },
    "amount": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "string"
        }
      ],
      "title": "Amount"
    },
    "currency": {
      "title": "Currency",
      "type": "string"
    },
    "destination_amount": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination Amount"
    },
    "destination_currency": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination Currency"
    }
  },
  "required": [
    "saga_id",
    "payment_id",
    "step",
    "operation_id",
    "source_account_id",
    "amount",
    "currency"
  ],
  "title": "FundsCaptured",
  "type": "object"
}
```

</details>

### `funds.credit_failed` (v1, event)

* Topic: `funds.credit_failed` · Producer: `account-service` · Registry subject: `finflow.funds.credit_failed.v1`
* EN: Credit failed.
* TR: Alacak kaydı başarısız.

| Field | Type | Required |
|---|---|---|
| `saga_id` | string (uuid) | yes |
| `payment_id` | string (uuid) | yes |
| `step` | SagaStep | yes |
| `reason_code` | string | yes |
| `reason` | string | yes |
| `operation_id` | string | yes |
| `account_id` | string (uuid) | yes |

<details><summary>JSON Schema</summary>

```json
{
  "$defs": {
    "SagaStep": {
      "enum": [
        "VALIDATE_ACCOUNTS",
        "FRAUD_CHECK",
        "AWAITING_REVIEW",
        "RESERVE_FUNDS",
        "POST_LEDGER",
        "CAPTURE_FUNDS",
        "CREDIT_FUNDS",
        "COMPLETE",
        "RELEASE_FUNDS",
        "POST_REVERSAL",
        "FAIL"
      ],
      "title": "SagaStep",
      "type": "string"
    }
  },
  "properties": {
    "saga_id": {
      "format": "uuid",
      "title": "Saga Id",
      "type": "string"
    },
    "payment_id": {
      "format": "uuid",
      "title": "Payment Id",
      "type": "string"
    },
    "step": {
      "$ref": "#/$defs/SagaStep"
    },
    "reason_code": {
      "title": "Reason Code",
      "type": "string"
    },
    "reason": {
      "title": "Reason",
      "type": "string"
    },
    "operation_id": {
      "title": "Operation Id",
      "type": "string"
    },
    "account_id": {
      "format": "uuid",
      "title": "Account Id",
      "type": "string"
    }
  },
  "required": [
    "saga_id",
    "payment_id",
    "step",
    "reason_code",
    "reason",
    "operation_id",
    "account_id"
  ],
  "title": "FundsCreditFailed",
  "type": "object"
}
```

</details>

### `funds.credited` (v1, event)

* Topic: `funds.credited` · Producer: `account-service` · Registry subject: `finflow.funds.credited.v1`
* EN: Account credited.
* TR: Hesaba alacak kaydedildi.

| Field | Type | Required |
|---|---|---|
| `saga_id` | string (uuid) | yes |
| `payment_id` | string (uuid) | yes |
| `step` | SagaStep | yes |
| `operation_id` | string | yes |
| `account_id` | string (uuid) | yes |
| `amount` | number | string | yes |
| `currency` | string | yes |

<details><summary>JSON Schema</summary>

```json
{
  "$defs": {
    "SagaStep": {
      "enum": [
        "VALIDATE_ACCOUNTS",
        "FRAUD_CHECK",
        "AWAITING_REVIEW",
        "RESERVE_FUNDS",
        "POST_LEDGER",
        "CAPTURE_FUNDS",
        "CREDIT_FUNDS",
        "COMPLETE",
        "RELEASE_FUNDS",
        "POST_REVERSAL",
        "FAIL"
      ],
      "title": "SagaStep",
      "type": "string"
    }
  },
  "properties": {
    "saga_id": {
      "format": "uuid",
      "title": "Saga Id",
      "type": "string"
    },
    "payment_id": {
      "format": "uuid",
      "title": "Payment Id",
      "type": "string"
    },
    "step": {
      "$ref": "#/$defs/SagaStep"
    },
    "operation_id": {
      "title": "Operation Id",
      "type": "string"
    },
    "account_id": {
      "format": "uuid",
      "title": "Account Id",
      "type": "string"
    },
    "amount": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "string"
        }
      ],
      "title": "Amount"
    },
    "currency": {
      "title": "Currency",
      "type": "string"
    }
  },
  "required": [
    "saga_id",
    "payment_id",
    "step",
    "operation_id",
    "account_id",
    "amount",
    "currency"
  ],
  "title": "FundsCredited",
  "type": "object"
}
```

</details>

### `funds.released` (v1, event)

* Topic: `funds.released` · Producer: `account-service` · Registry subject: `finflow.funds.released.v1`
* EN: Reservation released.
* TR: Rezervasyon serbest bırakıldı.

| Field | Type | Required |
|---|---|---|
| `saga_id` | string (uuid) | yes |
| `payment_id` | string (uuid) | yes |
| `step` | SagaStep | yes |
| `operation_id` | string | yes |
| `account_id` | string | null | no |
| `amount` | number | string | no |
| `currency` | string | null | no |
| `released` | boolean | yes |

<details><summary>JSON Schema</summary>

```json
{
  "$defs": {
    "SagaStep": {
      "enum": [
        "VALIDATE_ACCOUNTS",
        "FRAUD_CHECK",
        "AWAITING_REVIEW",
        "RESERVE_FUNDS",
        "POST_LEDGER",
        "CAPTURE_FUNDS",
        "CREDIT_FUNDS",
        "COMPLETE",
        "RELEASE_FUNDS",
        "POST_REVERSAL",
        "FAIL"
      ],
      "title": "SagaStep",
      "type": "string"
    }
  },
  "properties": {
    "saga_id": {
      "format": "uuid",
      "title": "Saga Id",
      "type": "string"
    },
    "payment_id": {
      "format": "uuid",
      "title": "Payment Id",
      "type": "string"
    },
    "step": {
      "$ref": "#/$defs/SagaStep"
    },
    "operation_id": {
      "title": "Operation Id",
      "type": "string"
    },
    "account_id": {
      "anyOf": [
        {
          "format": "uuid",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Account Id"
    },
    "amount": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "string"
        }
      ],
      "default": "0",
      "title": "Amount"
    },
    "currency": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Currency"
    },
    "released": {
      "title": "Released",
      "type": "boolean"
    }
  },
  "required": [
    "saga_id",
    "payment_id",
    "step",
    "operation_id",
    "released"
  ],
  "title": "FundsReleased",
  "type": "object"
}
```

</details>

### `funds.reservation_failed` (v1, event)

* Topic: `funds.reservation_failed` · Producer: `account-service` · Registry subject: `finflow.funds.reservation_failed.v1`
* EN: Reservation failed.
* TR: Rezervasyon başarısız.

| Field | Type | Required |
|---|---|---|
| `saga_id` | string (uuid) | yes |
| `payment_id` | string (uuid) | yes |
| `step` | SagaStep | yes |
| `reason_code` | string | yes |
| `reason` | string | yes |
| `operation_id` | string | yes |
| `account_id` | string (uuid) | yes |

<details><summary>JSON Schema</summary>

```json
{
  "$defs": {
    "SagaStep": {
      "enum": [
        "VALIDATE_ACCOUNTS",
        "FRAUD_CHECK",
        "AWAITING_REVIEW",
        "RESERVE_FUNDS",
        "POST_LEDGER",
        "CAPTURE_FUNDS",
        "CREDIT_FUNDS",
        "COMPLETE",
        "RELEASE_FUNDS",
        "POST_REVERSAL",
        "FAIL"
      ],
      "title": "SagaStep",
      "type": "string"
    }
  },
  "properties": {
    "saga_id": {
      "format": "uuid",
      "title": "Saga Id",
      "type": "string"
    },
    "payment_id": {
      "format": "uuid",
      "title": "Payment Id",
      "type": "string"
    },
    "step": {
      "$ref": "#/$defs/SagaStep"
    },
    "reason_code": {
      "title": "Reason Code",
      "type": "string"
    },
    "reason": {
      "title": "Reason",
      "type": "string"
    },
    "operation_id": {
      "title": "Operation Id",
      "type": "string"
    },
    "account_id": {
      "format": "uuid",
      "title": "Account Id",
      "type": "string"
    }
  },
  "required": [
    "saga_id",
    "payment_id",
    "step",
    "reason_code",
    "reason",
    "operation_id",
    "account_id"
  ],
  "title": "FundsReservationFailed",
  "type": "object"
}
```

</details>

### `funds.reserved` (v1, event)

* Topic: `funds.reserved` · Producer: `account-service` · Registry subject: `finflow.funds.reserved.v1`
* EN: Funds reserved.
* TR: Fon rezerve edildi.

| Field | Type | Required |
|---|---|---|
| `saga_id` | string (uuid) | yes |
| `payment_id` | string (uuid) | yes |
| `step` | SagaStep | yes |
| `operation_id` | string | yes |
| `reservation_id` | string (uuid) | yes |
| `account_id` | string (uuid) | yes |
| `amount` | number | string | yes |
| `currency` | string | yes |
| `available_balance_after` | number | string | yes |

<details><summary>JSON Schema</summary>

```json
{
  "$defs": {
    "SagaStep": {
      "enum": [
        "VALIDATE_ACCOUNTS",
        "FRAUD_CHECK",
        "AWAITING_REVIEW",
        "RESERVE_FUNDS",
        "POST_LEDGER",
        "CAPTURE_FUNDS",
        "CREDIT_FUNDS",
        "COMPLETE",
        "RELEASE_FUNDS",
        "POST_REVERSAL",
        "FAIL"
      ],
      "title": "SagaStep",
      "type": "string"
    }
  },
  "properties": {
    "saga_id": {
      "format": "uuid",
      "title": "Saga Id",
      "type": "string"
    },
    "payment_id": {
      "format": "uuid",
      "title": "Payment Id",
      "type": "string"
    },
    "step": {
      "$ref": "#/$defs/SagaStep"
    },
    "operation_id": {
      "title": "Operation Id",
      "type": "string"
    },
    "reservation_id": {
      "format": "uuid",
      "title": "Reservation Id",
      "type": "string"
    },
    "account_id": {
      "format": "uuid",
      "title": "Account Id",
      "type": "string"
    },
    "amount": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "string"
        }
      ],
      "title": "Amount"
    },
    "currency": {
      "title": "Currency",
      "type": "string"
    },
    "available_balance_after": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "string"
        }
      ],
      "title": "Available Balance After"
    }
  },
  "required": [
    "saga_id",
    "payment_id",
    "step",
    "operation_id",
    "reservation_id",
    "account_id",
    "amount",
    "currency",
    "available_balance_after"
  ],
  "title": "FundsReserved",
  "type": "object"
}
```

</details>

### `ledger.posted` (v1, event)

* Topic: `ledger.posted` · Producer: `ledger-service` · Registry subject: `finflow.ledger.posted.v1`
* EN: Balanced entry posted.
* TR: Dengeli kayıt deftere işlendi.

| Field | Type | Required |
|---|---|---|
| `saga_id` | string | null | no |
| `payment_id` | string | null | no |
| `step` | SagaStep | null | no |
| `entry_id` | string (uuid) | yes |
| `reference` | string | yes |
| `entry_type` | EntryType | yes |
| `currency` | string | yes |
| `reverses_reference` | string | null | no |
| `posted_at` | string (date-time) | yes |
| `lines` | array | yes |

<details><summary>JSON Schema</summary>

```json
{
  "$defs": {
    "Direction": {
      "enum": [
        "DEBIT",
        "CREDIT"
      ],
      "title": "Direction",
      "type": "string"
    },
    "EntryType": {
      "enum": [
        "TRANSFER",
        "DEPOSIT",
        "WITHDRAWAL",
        "REFUND",
        "REVERSAL",
        "FX_REVALUATION"
      ],
      "title": "EntryType",
      "type": "string"
    },
    "PostedLine": {
      "properties": {
        "account_ref": {
          "title": "Account Ref",
          "type": "string"
        },
        "ledger_account_id": {
          "format": "uuid",
          "title": "Ledger Account Id",
          "type": "string"
        },
        "customer_id": {
          "anyOf": [
            {
              "format": "uuid",
              "type": "string"
            },
            {
              "type": "null"
            }
          ],
          "default": null,
          "title": "Customer Id"
        },
        "direction": {
          "$ref": "#/$defs/Direction"
        },
        "amount": {
          "anyOf": [
            {
              "type": "number"
            },
            {
              "type": "string"
            }
          ],
          "title": "Amount"
        },
        "balance_after": {
          "anyOf": [
            {
              "type": "number"
            },
            {
              "type": "string"
            },
            {
              "type": "null"
            }
          ],
          "default": null,
          "title": "Balance After"
        },
        "currency": {
          "anyOf": [
            {
              "type": "string"
            },
            {
              "type": "null"
            }
          ],
          "default": null,
          "title": "Currency"
        }
      },
      "required": [
        "account_ref",
        "ledger_account_id",
        "direction",
        "amount"
      ],
      "title": "PostedLine",
      "type": "object"
    },
    "SagaStep": {
      "enum": [
        "VALIDATE_ACCOUNTS",
        "FRAUD_CHECK",
        "AWAITING_REVIEW",
        "RESERVE_FUNDS",
        "POST_LEDGER",
        "CAPTURE_FUNDS",
        "CREDIT_FUNDS",
        "COMPLETE",
        "RELEASE_FUNDS",
        "POST_REVERSAL",
        "FAIL"
      ],
      "title": "SagaStep",
      "type": "string"
    }
  },
  "properties": {
    "saga_id": {
      "anyOf": [
        {
          "format": "uuid",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Saga Id"
    },
    "payment_id": {
      "anyOf": [
        {
          "format": "uuid",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Payment Id"
    },
    "step": {
      "anyOf": [
        {
          "$ref": "#/$defs/SagaStep"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "entry_id": {
      "format": "uuid",
      "title": "Entry Id",
      "type": "string"
    },
    "reference": {
      "title": "Reference",
      "type": "string"
    },
    "entry_type": {
      "$ref": "#/$defs/EntryType"
    },
    "currency": {
      "title": "Currency",
      "type": "string"
    },
    "reverses_reference": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Reverses Reference"
    },
    "posted_at": {
      "format": "date-time",
      "title": "Posted At",
      "type": "string"
    },
    "lines": {
      "items": {
        "$ref": "#/$defs/PostedLine"
      },
      "title": "Lines",
      "type": "array"
    }
  },
  "required": [
    "entry_id",
    "reference",
    "entry_type",
    "currency",
    "posted_at",
    "lines"
  ],
  "title": "LedgerPosted",
  "type": "object"
}
```

</details>

### `ledger.posting_failed` (v1, event)

* Topic: `ledger.posting_failed` · Producer: `ledger-service` · Registry subject: `finflow.ledger.posting_failed.v1`
* EN: Posting rejected.
* TR: Kayıt reddedildi.

| Field | Type | Required |
|---|---|---|
| `saga_id` | string (uuid) | yes |
| `payment_id` | string (uuid) | yes |
| `step` | SagaStep | yes |
| `reason_code` | string | yes |
| `reason` | string | yes |
| `reference` | string | yes |

<details><summary>JSON Schema</summary>

```json
{
  "$defs": {
    "SagaStep": {
      "enum": [
        "VALIDATE_ACCOUNTS",
        "FRAUD_CHECK",
        "AWAITING_REVIEW",
        "RESERVE_FUNDS",
        "POST_LEDGER",
        "CAPTURE_FUNDS",
        "CREDIT_FUNDS",
        "COMPLETE",
        "RELEASE_FUNDS",
        "POST_REVERSAL",
        "FAIL"
      ],
      "title": "SagaStep",
      "type": "string"
    }
  },
  "properties": {
    "saga_id": {
      "format": "uuid",
      "title": "Saga Id",
      "type": "string"
    },
    "payment_id": {
      "format": "uuid",
      "title": "Payment Id",
      "type": "string"
    },
    "step": {
      "$ref": "#/$defs/SagaStep"
    },
    "reason_code": {
      "title": "Reason Code",
      "type": "string"
    },
    "reason": {
      "title": "Reason",
      "type": "string"
    },
    "reference": {
      "title": "Reference",
      "type": "string"
    }
  },
  "required": [
    "saga_id",
    "payment_id",
    "step",
    "reason_code",
    "reason",
    "reference"
  ],
  "title": "LedgerPostingFailed",
  "type": "object"
}
```

</details>

### `notification.sent` (v1, event)

* Topic: `notification.sent` · Producer: `notification-service` · Registry subject: `finflow.notification.sent.v1`
* EN: Notification delivered.
* TR: Bildirim gönderildi.

| Field | Type | Required |
|---|---|---|
| `notification_id` | string (uuid) | yes |
| `customer_id` | string (uuid) | yes |
| `channel` | string | yes |
| `template` | string | yes |
| `payment_id` | string | null | no |
| `sent_at` | string (date-time) | yes |

<details><summary>JSON Schema</summary>

```json
{
  "properties": {
    "notification_id": {
      "format": "uuid",
      "title": "Notification Id",
      "type": "string"
    },
    "customer_id": {
      "format": "uuid",
      "title": "Customer Id",
      "type": "string"
    },
    "channel": {
      "title": "Channel",
      "type": "string"
    },
    "template": {
      "title": "Template",
      "type": "string"
    },
    "payment_id": {
      "anyOf": [
        {
          "format": "uuid",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Payment Id"
    },
    "sent_at": {
      "format": "date-time",
      "title": "Sent At",
      "type": "string"
    }
  },
  "required": [
    "notification_id",
    "customer_id",
    "channel",
    "template",
    "sent_at"
  ],
  "title": "NotificationSent",
  "type": "object"
}
```

</details>

### `payment.cancellation_requested` (v1, event)

* Topic: `payment.cancellation_requested` · Producer: `payment-service` · Registry subject: `finflow.payment.cancellation_requested.v1`
* EN: Cancellation of an in-flight payment requested.
* TR: İşlemdeki bir ödemenin iptali istendi.

| Field | Type | Required |
|---|---|---|
| `payment_id` | string (uuid) | yes |
| `requested_by` | string (uuid) | yes |
| `reason` | string | null | no |

<details><summary>JSON Schema</summary>

```json
{
  "properties": {
    "payment_id": {
      "format": "uuid",
      "title": "Payment Id",
      "type": "string"
    },
    "requested_by": {
      "format": "uuid",
      "title": "Requested By",
      "type": "string"
    },
    "reason": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Reason"
    }
  },
  "required": [
    "payment_id",
    "requested_by"
  ],
  "title": "PaymentCancellationRequested",
  "type": "object"
}
```

</details>

### `payment.cancelled` (v1, event)

* Topic: `payment.cancelled` · Producer: `payment-service` · Registry subject: `finflow.payment.cancelled.v1`
* EN: Payment cancelled.
* TR: Ödeme iptal edildi.

| Field | Type | Required |
|---|---|---|
| `payment_id` | string (uuid) | yes |
| `payment_type` | PaymentType | yes |
| `from_status` | PaymentStatus | null | no |
| `to_status` | PaymentStatus | yes |
| `initiator_id` | string (uuid) | yes |
| `source_account_id` | string | null | no |
| `destination_account_id` | string | null | no |
| `amount` | number | string | yes |
| `currency` | string | yes |
| `reason_code` | string | null | no |
| `reason` | string | null | no |
| `ledger_reference` | string | null | no |
| `created_at` | string | null | no |
| `changed_at` | string (date-time) | yes |
| `destination_amount` | number | string | null | no |
| `destination_currency` | string | null | no |

<details><summary>JSON Schema</summary>

```json
{
  "$defs": {
    "PaymentStatus": {
      "enum": [
        "CREATED",
        "VALIDATING",
        "FRAUD_CHECK",
        "FUNDS_RESERVED",
        "PROCESSING",
        "COMPLETED",
        "FAILED",
        "REVERSING",
        "REVERSED",
        "CANCELLED"
      ],
      "title": "PaymentStatus",
      "type": "string"
    },
    "PaymentType": {
      "enum": [
        "TRANSFER",
        "WALLET_TRANSFER",
        "DEPOSIT",
        "WITHDRAWAL",
        "REFUND"
      ],
      "title": "PaymentType",
      "type": "string"
    }
  },
  "description": "Payload of ``payment.status_changed`` and the specific lifecycle topics.",
  "properties": {
    "payment_id": {
      "format": "uuid",
      "title": "Payment Id",
      "type": "string"
    },
    "payment_type": {
      "$ref": "#/$defs/PaymentType"
    },
    "from_status": {
      "anyOf": [
        {
          "$ref": "#/$defs/PaymentStatus"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "to_status": {
      "$ref": "#/$defs/PaymentStatus"
    },
    "initiator_id": {
      "format": "uuid",
      "title": "Initiator Id",
      "type": "string"
    },
    "source_account_id": {
      "anyOf": [
        {
          "format": "uuid",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Source Account Id"
    },
    "destination_account_id": {
      "anyOf": [
        {
          "format": "uuid",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination Account Id"
    },
    "amount": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "string"
        }
      ],
      "title": "Amount"
    },
    "currency": {
      "title": "Currency",
      "type": "string"
    },
    "reason_code": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Reason Code"
    },
    "reason": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Reason"
    },
    "ledger_reference": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Ledger Reference"
    },
    "created_at": {
      "anyOf": [
        {
          "format": "date-time",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Created At"
    },
    "changed_at": {
      "format": "date-time",
      "title": "Changed At",
      "type": "string"
    },
    "destination_amount": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination Amount"
    },
    "destination_currency": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination Currency"
    }
  },
  "required": [
    "payment_id",
    "payment_type",
    "to_status",
    "initiator_id",
    "amount",
    "currency",
    "changed_at"
  ],
  "title": "PaymentLifecycleEvent",
  "type": "object"
}
```

</details>

### `payment.completed` (v1, event)

* Topic: `payment.completed` · Producer: `payment-service` · Registry subject: `finflow.payment.completed.v1`
* EN: Payment completed.
* TR: Ödeme tamamlandı.

| Field | Type | Required |
|---|---|---|
| `payment_id` | string (uuid) | yes |
| `payment_type` | PaymentType | yes |
| `from_status` | PaymentStatus | null | no |
| `to_status` | PaymentStatus | yes |
| `initiator_id` | string (uuid) | yes |
| `source_account_id` | string | null | no |
| `destination_account_id` | string | null | no |
| `amount` | number | string | yes |
| `currency` | string | yes |
| `reason_code` | string | null | no |
| `reason` | string | null | no |
| `ledger_reference` | string | null | no |
| `created_at` | string | null | no |
| `changed_at` | string (date-time) | yes |
| `destination_amount` | number | string | null | no |
| `destination_currency` | string | null | no |

<details><summary>JSON Schema</summary>

```json
{
  "$defs": {
    "PaymentStatus": {
      "enum": [
        "CREATED",
        "VALIDATING",
        "FRAUD_CHECK",
        "FUNDS_RESERVED",
        "PROCESSING",
        "COMPLETED",
        "FAILED",
        "REVERSING",
        "REVERSED",
        "CANCELLED"
      ],
      "title": "PaymentStatus",
      "type": "string"
    },
    "PaymentType": {
      "enum": [
        "TRANSFER",
        "WALLET_TRANSFER",
        "DEPOSIT",
        "WITHDRAWAL",
        "REFUND"
      ],
      "title": "PaymentType",
      "type": "string"
    }
  },
  "description": "Payload of ``payment.status_changed`` and the specific lifecycle topics.",
  "properties": {
    "payment_id": {
      "format": "uuid",
      "title": "Payment Id",
      "type": "string"
    },
    "payment_type": {
      "$ref": "#/$defs/PaymentType"
    },
    "from_status": {
      "anyOf": [
        {
          "$ref": "#/$defs/PaymentStatus"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "to_status": {
      "$ref": "#/$defs/PaymentStatus"
    },
    "initiator_id": {
      "format": "uuid",
      "title": "Initiator Id",
      "type": "string"
    },
    "source_account_id": {
      "anyOf": [
        {
          "format": "uuid",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Source Account Id"
    },
    "destination_account_id": {
      "anyOf": [
        {
          "format": "uuid",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination Account Id"
    },
    "amount": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "string"
        }
      ],
      "title": "Amount"
    },
    "currency": {
      "title": "Currency",
      "type": "string"
    },
    "reason_code": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Reason Code"
    },
    "reason": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Reason"
    },
    "ledger_reference": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Ledger Reference"
    },
    "created_at": {
      "anyOf": [
        {
          "format": "date-time",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Created At"
    },
    "changed_at": {
      "format": "date-time",
      "title": "Changed At",
      "type": "string"
    },
    "destination_amount": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination Amount"
    },
    "destination_currency": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination Currency"
    }
  },
  "required": [
    "payment_id",
    "payment_type",
    "to_status",
    "initiator_id",
    "amount",
    "currency",
    "changed_at"
  ],
  "title": "PaymentLifecycleEvent",
  "type": "object"
}
```

</details>

### `payment.failed` (v1, event)

* Topic: `payment.failed` · Producer: `payment-service` · Registry subject: `finflow.payment.failed.v1`
* EN: Payment failed (after compensation).
* TR: Ödeme başarısız oldu (telafi sonrası).

| Field | Type | Required |
|---|---|---|
| `payment_id` | string (uuid) | yes |
| `payment_type` | PaymentType | yes |
| `from_status` | PaymentStatus | null | no |
| `to_status` | PaymentStatus | yes |
| `initiator_id` | string (uuid) | yes |
| `source_account_id` | string | null | no |
| `destination_account_id` | string | null | no |
| `amount` | number | string | yes |
| `currency` | string | yes |
| `reason_code` | string | null | no |
| `reason` | string | null | no |
| `ledger_reference` | string | null | no |
| `created_at` | string | null | no |
| `changed_at` | string (date-time) | yes |
| `destination_amount` | number | string | null | no |
| `destination_currency` | string | null | no |

<details><summary>JSON Schema</summary>

```json
{
  "$defs": {
    "PaymentStatus": {
      "enum": [
        "CREATED",
        "VALIDATING",
        "FRAUD_CHECK",
        "FUNDS_RESERVED",
        "PROCESSING",
        "COMPLETED",
        "FAILED",
        "REVERSING",
        "REVERSED",
        "CANCELLED"
      ],
      "title": "PaymentStatus",
      "type": "string"
    },
    "PaymentType": {
      "enum": [
        "TRANSFER",
        "WALLET_TRANSFER",
        "DEPOSIT",
        "WITHDRAWAL",
        "REFUND"
      ],
      "title": "PaymentType",
      "type": "string"
    }
  },
  "description": "Payload of ``payment.status_changed`` and the specific lifecycle topics.",
  "properties": {
    "payment_id": {
      "format": "uuid",
      "title": "Payment Id",
      "type": "string"
    },
    "payment_type": {
      "$ref": "#/$defs/PaymentType"
    },
    "from_status": {
      "anyOf": [
        {
          "$ref": "#/$defs/PaymentStatus"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "to_status": {
      "$ref": "#/$defs/PaymentStatus"
    },
    "initiator_id": {
      "format": "uuid",
      "title": "Initiator Id",
      "type": "string"
    },
    "source_account_id": {
      "anyOf": [
        {
          "format": "uuid",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Source Account Id"
    },
    "destination_account_id": {
      "anyOf": [
        {
          "format": "uuid",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination Account Id"
    },
    "amount": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "string"
        }
      ],
      "title": "Amount"
    },
    "currency": {
      "title": "Currency",
      "type": "string"
    },
    "reason_code": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Reason Code"
    },
    "reason": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Reason"
    },
    "ledger_reference": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Ledger Reference"
    },
    "created_at": {
      "anyOf": [
        {
          "format": "date-time",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Created At"
    },
    "changed_at": {
      "format": "date-time",
      "title": "Changed At",
      "type": "string"
    },
    "destination_amount": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination Amount"
    },
    "destination_currency": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination Currency"
    }
  },
  "required": [
    "payment_id",
    "payment_type",
    "to_status",
    "initiator_id",
    "amount",
    "currency",
    "changed_at"
  ],
  "title": "PaymentLifecycleEvent",
  "type": "object"
}
```

</details>

### `payment.rejected` (v1, event)

* Topic: `payment.rejected` · Producer: `payment-service` · Registry subject: `finflow.payment.rejected.v1`
* EN: Payment rejected by validation or fraud.
* TR: Ödeme doğrulama veya dolandırıcılık kontrolünce reddedildi.

| Field | Type | Required |
|---|---|---|
| `payment_id` | string (uuid) | yes |
| `payment_type` | PaymentType | yes |
| `from_status` | PaymentStatus | null | no |
| `to_status` | PaymentStatus | yes |
| `initiator_id` | string (uuid) | yes |
| `source_account_id` | string | null | no |
| `destination_account_id` | string | null | no |
| `amount` | number | string | yes |
| `currency` | string | yes |
| `reason_code` | string | null | no |
| `reason` | string | null | no |
| `ledger_reference` | string | null | no |
| `created_at` | string | null | no |
| `changed_at` | string (date-time) | yes |
| `destination_amount` | number | string | null | no |
| `destination_currency` | string | null | no |

<details><summary>JSON Schema</summary>

```json
{
  "$defs": {
    "PaymentStatus": {
      "enum": [
        "CREATED",
        "VALIDATING",
        "FRAUD_CHECK",
        "FUNDS_RESERVED",
        "PROCESSING",
        "COMPLETED",
        "FAILED",
        "REVERSING",
        "REVERSED",
        "CANCELLED"
      ],
      "title": "PaymentStatus",
      "type": "string"
    },
    "PaymentType": {
      "enum": [
        "TRANSFER",
        "WALLET_TRANSFER",
        "DEPOSIT",
        "WITHDRAWAL",
        "REFUND"
      ],
      "title": "PaymentType",
      "type": "string"
    }
  },
  "description": "Payload of ``payment.status_changed`` and the specific lifecycle topics.",
  "properties": {
    "payment_id": {
      "format": "uuid",
      "title": "Payment Id",
      "type": "string"
    },
    "payment_type": {
      "$ref": "#/$defs/PaymentType"
    },
    "from_status": {
      "anyOf": [
        {
          "$ref": "#/$defs/PaymentStatus"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "to_status": {
      "$ref": "#/$defs/PaymentStatus"
    },
    "initiator_id": {
      "format": "uuid",
      "title": "Initiator Id",
      "type": "string"
    },
    "source_account_id": {
      "anyOf": [
        {
          "format": "uuid",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Source Account Id"
    },
    "destination_account_id": {
      "anyOf": [
        {
          "format": "uuid",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination Account Id"
    },
    "amount": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "string"
        }
      ],
      "title": "Amount"
    },
    "currency": {
      "title": "Currency",
      "type": "string"
    },
    "reason_code": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Reason Code"
    },
    "reason": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Reason"
    },
    "ledger_reference": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Ledger Reference"
    },
    "created_at": {
      "anyOf": [
        {
          "format": "date-time",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Created At"
    },
    "changed_at": {
      "format": "date-time",
      "title": "Changed At",
      "type": "string"
    },
    "destination_amount": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination Amount"
    },
    "destination_currency": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination Currency"
    }
  },
  "required": [
    "payment_id",
    "payment_type",
    "to_status",
    "initiator_id",
    "amount",
    "currency",
    "changed_at"
  ],
  "title": "PaymentLifecycleEvent",
  "type": "object"
}
```

</details>

### `payment.requested` (v1, event)

* Topic: `payment.requested` · Producer: `payment-service` · Registry subject: `finflow.payment.requested.v1`
* EN: A payment was accepted and must be processed.
* TR: Bir ödeme kabul edildi ve işlenmeli.

| Field | Type | Required |
|---|---|---|
| `payment_id` | string (uuid) | yes |
| `payment_type` | PaymentType | yes |
| `initiator_id` | string (uuid) | yes |
| `source_account_id` | string | null | no |
| `destination_account_id` | string | null | no |
| `amount` | number | string | yes |
| `currency` | string | yes |
| `description` | string | null | no |
| `original_payment_id` | string | null | no |
| `requested_at` | string (date-time) | yes |
| `destination_amount` | number | string | null | no |
| `destination_currency` | string | null | no |
| `fx_rate` | number | string | null | no |
| `fx_mid_rate` | number | string | null | no |

<details><summary>JSON Schema</summary>

```json
{
  "$defs": {
    "PaymentType": {
      "enum": [
        "TRANSFER",
        "WALLET_TRANSFER",
        "DEPOSIT",
        "WITHDRAWAL",
        "REFUND"
      ],
      "title": "PaymentType",
      "type": "string"
    }
  },
  "properties": {
    "payment_id": {
      "format": "uuid",
      "title": "Payment Id",
      "type": "string"
    },
    "payment_type": {
      "$ref": "#/$defs/PaymentType"
    },
    "initiator_id": {
      "format": "uuid",
      "title": "Initiator Id",
      "type": "string"
    },
    "source_account_id": {
      "anyOf": [
        {
          "format": "uuid",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Source Account Id"
    },
    "destination_account_id": {
      "anyOf": [
        {
          "format": "uuid",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination Account Id"
    },
    "amount": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "string"
        }
      ],
      "title": "Amount"
    },
    "currency": {
      "title": "Currency",
      "type": "string"
    },
    "description": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Description"
    },
    "original_payment_id": {
      "anyOf": [
        {
          "format": "uuid",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Original Payment Id"
    },
    "requested_at": {
      "format": "date-time",
      "title": "Requested At",
      "type": "string"
    },
    "destination_amount": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination Amount"
    },
    "destination_currency": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination Currency"
    },
    "fx_rate": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Fx Rate"
    },
    "fx_mid_rate": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Fx Mid Rate"
    }
  },
  "required": [
    "payment_id",
    "payment_type",
    "initiator_id",
    "amount",
    "currency",
    "requested_at"
  ],
  "title": "PaymentRequested",
  "type": "object"
}
```

</details>

### `payment.reversal_requested` (v1, event)

* Topic: `payment.reversal_requested` · Producer: `payment-service` · Registry subject: `finflow.payment.reversal_requested.v1`
* EN: Reversal of a completed payment requested.
* TR: Tamamlanmış bir ödemenin ters kaydı istendi.

| Field | Type | Required |
|---|---|---|
| `payment_id` | string (uuid) | yes |
| `payment_type` | PaymentType | yes |
| `requested_by` | string (uuid) | yes |
| `reason` | string | yes |
| `initiator_id` | string (uuid) | yes |
| `source_account_id` | string | null | no |
| `destination_account_id` | string | null | no |
| `amount` | number | string | yes |
| `currency` | string | yes |
| `ledger_reference` | string | yes |
| `destination_amount` | number | string | null | no |
| `destination_currency` | string | null | no |

<details><summary>JSON Schema</summary>

```json
{
  "$defs": {
    "PaymentType": {
      "enum": [
        "TRANSFER",
        "WALLET_TRANSFER",
        "DEPOSIT",
        "WITHDRAWAL",
        "REFUND"
      ],
      "title": "PaymentType",
      "type": "string"
    }
  },
  "properties": {
    "payment_id": {
      "format": "uuid",
      "title": "Payment Id",
      "type": "string"
    },
    "payment_type": {
      "$ref": "#/$defs/PaymentType"
    },
    "requested_by": {
      "format": "uuid",
      "title": "Requested By",
      "type": "string"
    },
    "reason": {
      "title": "Reason",
      "type": "string"
    },
    "initiator_id": {
      "format": "uuid",
      "title": "Initiator Id",
      "type": "string"
    },
    "source_account_id": {
      "anyOf": [
        {
          "format": "uuid",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Source Account Id"
    },
    "destination_account_id": {
      "anyOf": [
        {
          "format": "uuid",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination Account Id"
    },
    "amount": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "string"
        }
      ],
      "title": "Amount"
    },
    "currency": {
      "title": "Currency",
      "type": "string"
    },
    "ledger_reference": {
      "title": "Ledger Reference",
      "type": "string"
    },
    "destination_amount": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination Amount"
    },
    "destination_currency": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination Currency"
    }
  },
  "required": [
    "payment_id",
    "payment_type",
    "requested_by",
    "reason",
    "initiator_id",
    "amount",
    "currency",
    "ledger_reference"
  ],
  "title": "PaymentReversalRequested",
  "type": "object"
}
```

</details>

### `payment.reversed` (v1, event)

* Topic: `payment.reversed` · Producer: `payment-service` · Registry subject: `finflow.payment.reversed.v1`
* EN: Payment reversed with compensating entries.
* TR: Ödeme telafi kayıtlarıyla ters çevrildi.

| Field | Type | Required |
|---|---|---|
| `payment_id` | string (uuid) | yes |
| `payment_type` | PaymentType | yes |
| `from_status` | PaymentStatus | null | no |
| `to_status` | PaymentStatus | yes |
| `initiator_id` | string (uuid) | yes |
| `source_account_id` | string | null | no |
| `destination_account_id` | string | null | no |
| `amount` | number | string | yes |
| `currency` | string | yes |
| `reason_code` | string | null | no |
| `reason` | string | null | no |
| `ledger_reference` | string | null | no |
| `created_at` | string | null | no |
| `changed_at` | string (date-time) | yes |
| `destination_amount` | number | string | null | no |
| `destination_currency` | string | null | no |

<details><summary>JSON Schema</summary>

```json
{
  "$defs": {
    "PaymentStatus": {
      "enum": [
        "CREATED",
        "VALIDATING",
        "FRAUD_CHECK",
        "FUNDS_RESERVED",
        "PROCESSING",
        "COMPLETED",
        "FAILED",
        "REVERSING",
        "REVERSED",
        "CANCELLED"
      ],
      "title": "PaymentStatus",
      "type": "string"
    },
    "PaymentType": {
      "enum": [
        "TRANSFER",
        "WALLET_TRANSFER",
        "DEPOSIT",
        "WITHDRAWAL",
        "REFUND"
      ],
      "title": "PaymentType",
      "type": "string"
    }
  },
  "description": "Payload of ``payment.status_changed`` and the specific lifecycle topics.",
  "properties": {
    "payment_id": {
      "format": "uuid",
      "title": "Payment Id",
      "type": "string"
    },
    "payment_type": {
      "$ref": "#/$defs/PaymentType"
    },
    "from_status": {
      "anyOf": [
        {
          "$ref": "#/$defs/PaymentStatus"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "to_status": {
      "$ref": "#/$defs/PaymentStatus"
    },
    "initiator_id": {
      "format": "uuid",
      "title": "Initiator Id",
      "type": "string"
    },
    "source_account_id": {
      "anyOf": [
        {
          "format": "uuid",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Source Account Id"
    },
    "destination_account_id": {
      "anyOf": [
        {
          "format": "uuid",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination Account Id"
    },
    "amount": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "string"
        }
      ],
      "title": "Amount"
    },
    "currency": {
      "title": "Currency",
      "type": "string"
    },
    "reason_code": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Reason Code"
    },
    "reason": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Reason"
    },
    "ledger_reference": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Ledger Reference"
    },
    "created_at": {
      "anyOf": [
        {
          "format": "date-time",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Created At"
    },
    "changed_at": {
      "format": "date-time",
      "title": "Changed At",
      "type": "string"
    },
    "destination_amount": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination Amount"
    },
    "destination_currency": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination Currency"
    }
  },
  "required": [
    "payment_id",
    "payment_type",
    "to_status",
    "initiator_id",
    "amount",
    "currency",
    "changed_at"
  ],
  "title": "PaymentLifecycleEvent",
  "type": "object"
}
```

</details>

### `payment.status_changed` (v1, event)

* Topic: `payment.status_changed` · Producer: `payment-service` · Registry subject: `finflow.payment.status_changed.v1`
* EN: Any payment status transition.
* TR: Herhangi bir ödeme durum geçişi.

| Field | Type | Required |
|---|---|---|
| `payment_id` | string (uuid) | yes |
| `payment_type` | PaymentType | yes |
| `from_status` | PaymentStatus | null | no |
| `to_status` | PaymentStatus | yes |
| `initiator_id` | string (uuid) | yes |
| `source_account_id` | string | null | no |
| `destination_account_id` | string | null | no |
| `amount` | number | string | yes |
| `currency` | string | yes |
| `reason_code` | string | null | no |
| `reason` | string | null | no |
| `ledger_reference` | string | null | no |
| `created_at` | string | null | no |
| `changed_at` | string (date-time) | yes |
| `destination_amount` | number | string | null | no |
| `destination_currency` | string | null | no |

<details><summary>JSON Schema</summary>

```json
{
  "$defs": {
    "PaymentStatus": {
      "enum": [
        "CREATED",
        "VALIDATING",
        "FRAUD_CHECK",
        "FUNDS_RESERVED",
        "PROCESSING",
        "COMPLETED",
        "FAILED",
        "REVERSING",
        "REVERSED",
        "CANCELLED"
      ],
      "title": "PaymentStatus",
      "type": "string"
    },
    "PaymentType": {
      "enum": [
        "TRANSFER",
        "WALLET_TRANSFER",
        "DEPOSIT",
        "WITHDRAWAL",
        "REFUND"
      ],
      "title": "PaymentType",
      "type": "string"
    }
  },
  "description": "Payload of ``payment.status_changed`` and the specific lifecycle topics.",
  "properties": {
    "payment_id": {
      "format": "uuid",
      "title": "Payment Id",
      "type": "string"
    },
    "payment_type": {
      "$ref": "#/$defs/PaymentType"
    },
    "from_status": {
      "anyOf": [
        {
          "$ref": "#/$defs/PaymentStatus"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "to_status": {
      "$ref": "#/$defs/PaymentStatus"
    },
    "initiator_id": {
      "format": "uuid",
      "title": "Initiator Id",
      "type": "string"
    },
    "source_account_id": {
      "anyOf": [
        {
          "format": "uuid",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Source Account Id"
    },
    "destination_account_id": {
      "anyOf": [
        {
          "format": "uuid",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination Account Id"
    },
    "amount": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "string"
        }
      ],
      "title": "Amount"
    },
    "currency": {
      "title": "Currency",
      "type": "string"
    },
    "reason_code": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Reason Code"
    },
    "reason": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Reason"
    },
    "ledger_reference": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Ledger Reference"
    },
    "created_at": {
      "anyOf": [
        {
          "format": "date-time",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Created At"
    },
    "changed_at": {
      "format": "date-time",
      "title": "Changed At",
      "type": "string"
    },
    "destination_amount": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination Amount"
    },
    "destination_currency": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination Currency"
    }
  },
  "required": [
    "payment_id",
    "payment_type",
    "to_status",
    "initiator_id",
    "amount",
    "currency",
    "changed_at"
  ],
  "title": "PaymentLifecycleEvent",
  "type": "object"
}
```

</details>

### `payment.validated` (v1, event)

* Topic: `payment.validated` · Producer: `payment-service` · Registry subject: `finflow.payment.validated.v1`
* EN: Accounts validated (VALIDATING → FRAUD_CHECK).
* TR: Hesaplar doğrulandı.

| Field | Type | Required |
|---|---|---|
| `payment_id` | string (uuid) | yes |
| `payment_type` | PaymentType | yes |
| `from_status` | PaymentStatus | null | no |
| `to_status` | PaymentStatus | yes |
| `initiator_id` | string (uuid) | yes |
| `source_account_id` | string | null | no |
| `destination_account_id` | string | null | no |
| `amount` | number | string | yes |
| `currency` | string | yes |
| `reason_code` | string | null | no |
| `reason` | string | null | no |
| `ledger_reference` | string | null | no |
| `created_at` | string | null | no |
| `changed_at` | string (date-time) | yes |
| `destination_amount` | number | string | null | no |
| `destination_currency` | string | null | no |

<details><summary>JSON Schema</summary>

```json
{
  "$defs": {
    "PaymentStatus": {
      "enum": [
        "CREATED",
        "VALIDATING",
        "FRAUD_CHECK",
        "FUNDS_RESERVED",
        "PROCESSING",
        "COMPLETED",
        "FAILED",
        "REVERSING",
        "REVERSED",
        "CANCELLED"
      ],
      "title": "PaymentStatus",
      "type": "string"
    },
    "PaymentType": {
      "enum": [
        "TRANSFER",
        "WALLET_TRANSFER",
        "DEPOSIT",
        "WITHDRAWAL",
        "REFUND"
      ],
      "title": "PaymentType",
      "type": "string"
    }
  },
  "description": "Payload of ``payment.status_changed`` and the specific lifecycle topics.",
  "properties": {
    "payment_id": {
      "format": "uuid",
      "title": "Payment Id",
      "type": "string"
    },
    "payment_type": {
      "$ref": "#/$defs/PaymentType"
    },
    "from_status": {
      "anyOf": [
        {
          "$ref": "#/$defs/PaymentStatus"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "to_status": {
      "$ref": "#/$defs/PaymentStatus"
    },
    "initiator_id": {
      "format": "uuid",
      "title": "Initiator Id",
      "type": "string"
    },
    "source_account_id": {
      "anyOf": [
        {
          "format": "uuid",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Source Account Id"
    },
    "destination_account_id": {
      "anyOf": [
        {
          "format": "uuid",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination Account Id"
    },
    "amount": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "string"
        }
      ],
      "title": "Amount"
    },
    "currency": {
      "title": "Currency",
      "type": "string"
    },
    "reason_code": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Reason Code"
    },
    "reason": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Reason"
    },
    "ledger_reference": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Ledger Reference"
    },
    "created_at": {
      "anyOf": [
        {
          "format": "date-time",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Created At"
    },
    "changed_at": {
      "format": "date-time",
      "title": "Changed At",
      "type": "string"
    },
    "destination_amount": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination Amount"
    },
    "destination_currency": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination Currency"
    }
  },
  "required": [
    "payment_id",
    "payment_type",
    "to_status",
    "initiator_id",
    "amount",
    "currency",
    "changed_at"
  ],
  "title": "PaymentLifecycleEvent",
  "type": "object"
}
```

</details>

### `reconciliation.completed` (v1, event)

* Topic: `reconciliation.completed` · Producer: `reporting-service` · Registry subject: `finflow.reconciliation.completed.v1`
* EN: Reconciliation run finished.
* TR: Mutabakat çalışması tamamlandı.

| Field | Type | Required |
|---|---|---|
| `report_id` | string (uuid) | yes |
| `status` | string | yes |
| `discrepancy_count` | integer | yes |
| `run_at` | string (date-time) | yes |

<details><summary>JSON Schema</summary>

```json
{
  "properties": {
    "report_id": {
      "format": "uuid",
      "title": "Report Id",
      "type": "string"
    },
    "status": {
      "title": "Status",
      "type": "string"
    },
    "discrepancy_count": {
      "title": "Discrepancy Count",
      "type": "integer"
    },
    "run_at": {
      "format": "date-time",
      "title": "Run At",
      "type": "string"
    }
  },
  "required": [
    "report_id",
    "status",
    "discrepancy_count",
    "run_at"
  ],
  "title": "ReconciliationCompleted",
  "type": "object"
}
```

</details>

### `saga.state_changed` (v1, event)

* Topic: `saga.state_changed` · Producer: `orchestrator-service` · Registry subject: `finflow.saga.state_changed.v1`
* EN: Saga step progressed.
* TR: Saga adımı ilerledi.

| Field | Type | Required |
|---|---|---|
| `saga_id` | string (uuid) | yes |
| `payment_id` | string (uuid) | yes |
| `saga_type` | SagaType | yes |
| `status` | SagaStatus | yes |
| `step` | string | yes |
| `step_status` | string | yes |
| `service` | string | null | no |
| `attempts` | integer | no |
| `details` | object | no |
| `occurred_at` | string (date-time) | yes |

<details><summary>JSON Schema</summary>

```json
{
  "$defs": {
    "SagaStatus": {
      "enum": [
        "RUNNING",
        "AWAITING_REVIEW",
        "COMPENSATING",
        "COMPLETED",
        "FAILED",
        "CANCELLED",
        "STUCK"
      ],
      "title": "SagaStatus",
      "type": "string"
    },
    "SagaType": {
      "enum": [
        "TRANSFER",
        "DEPOSIT",
        "WITHDRAWAL",
        "REVERSAL"
      ],
      "title": "SagaType",
      "type": "string"
    }
  },
  "properties": {
    "saga_id": {
      "format": "uuid",
      "title": "Saga Id",
      "type": "string"
    },
    "payment_id": {
      "format": "uuid",
      "title": "Payment Id",
      "type": "string"
    },
    "saga_type": {
      "$ref": "#/$defs/SagaType"
    },
    "status": {
      "$ref": "#/$defs/SagaStatus"
    },
    "step": {
      "title": "Step",
      "type": "string"
    },
    "step_status": {
      "title": "Step Status",
      "type": "string"
    },
    "service": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Service"
    },
    "attempts": {
      "default": 0,
      "title": "Attempts",
      "type": "integer"
    },
    "details": {
      "additionalProperties": true,
      "title": "Details",
      "type": "object"
    },
    "occurred_at": {
      "format": "date-time",
      "title": "Occurred At",
      "type": "string"
    }
  },
  "required": [
    "saga_id",
    "payment_id",
    "saga_type",
    "status",
    "step",
    "step_status",
    "occurred_at"
  ],
  "title": "SagaStateChanged",
  "type": "object"
}
```

</details>

