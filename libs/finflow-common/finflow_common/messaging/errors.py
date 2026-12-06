"""Consumer/producer error taxonomy. / Tüketici/üretici hata sınıflandırması."""


class RetryableError(Exception):
    """Transient failure: message goes to the retry topic with backoff. / Geçici hata: yeniden denenir."""


class NonRetryableError(Exception):
    """Permanent failure: message goes straight to the DLQ. / Kalıcı hata: doğrudan DLQ'ya gider."""


class PublishError(Exception):
    """The broker did not acknowledge a message. / Broker mesajı onaylamadı."""


class TransactionAborted(PublishError):
    """The message itself was fine, but its Kafka transaction was aborted because another message of the same
    transaction (or the commit) failed. Nothing of the transaction is visible to ``read_committed`` consumers.

    Mesajın kendisi sorunsuzdu; aynı transaction'daki başka bir mesaj (veya commit) başarısız olduğu için
    transaction iptal edildi. ``read_committed`` tüketiciler transaction'dan hiçbir şey görmez."""


def has_culprit(results: list[Exception | None]) -> bool:
    """True if a failed batch names the message(s) that caused it (then the ``TransactionAborted`` rest is
    collateral and can be retried at once). / Başarısız partide suçlu mesaj belli mi?"""
    return any(r is not None and not isinstance(r, TransactionAborted) for r in results)
