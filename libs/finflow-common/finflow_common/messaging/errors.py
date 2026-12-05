"""Consumer/producer error taxonomy. / Tüketici/üretici hata sınıflandırması."""


class RetryableError(Exception):
    """Transient failure: message goes to the retry topic with backoff. / Geçici hata: yeniden denenir."""


class NonRetryableError(Exception):
    """Permanent failure: message goes straight to the DLQ. / Kalıcı hata: doğrudan DLQ'ya gider."""


class PublishError(Exception):
    """The broker did not acknowledge a message. / Broker mesajı onaylamadı."""
