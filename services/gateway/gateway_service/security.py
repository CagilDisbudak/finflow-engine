"""JWT pre-verification at the edge. / Uç noktada JWT ön doğrulaması.

The gateway rejects missing / invalid / expired tokens early; every service verifies the token again
(defence in depth). / Gateway eksik, geçersiz veya süresi dolmuş tokenları erken reddeder; her servis
tokenı yeniden doğrular (katmanlı savunma).

``TokenVerifier`` fetches JWKS with a blocking HTTP client on a cache miss, so in JWKS mode a token whose
``kid`` has not been seen yet is verified in a worker thread. Once a ``kid`` verified successfully its key is
in PyJWKClient's in-memory cache (``cache_keys=True``) and later tokens are verified inline (no I/O).
JWKS modunda yeni bir ``kid`` iş parçacığında doğrulanır; anahtar önbelleğe girdikten sonra doğrulama
olay döngüsünde (G/Ç olmadan) yapılır.
"""

from __future__ import annotations

import anyio
import jwt
from finflow_common.auth.principal import Principal
from finflow_common.auth.tokens import TokenVerifier, bearer_token

from gateway_service.config import GatewaySettings

MAX_KNOWN_KIDS = 32


class Authenticator:
    def __init__(self, verifier: TokenVerifier, *, offload: bool) -> None:
        self.verifier = verifier
        self.offload = offload
        self.known_kids: set[str] = set()

    @classmethod
    def from_settings(cls, settings: GatewaySettings) -> Authenticator:
        if settings.jwt_public_key:
            verifier = TokenVerifier(
                public_key=settings.jwt_public_key, issuer=settings.jwt_issuer, audience=settings.jwt_audience
            )
            return cls(verifier, offload=False)
        verifier = TokenVerifier(jwks_url=settings.jwks_url, issuer=settings.jwt_issuer, audience=settings.jwt_audience)
        return cls(verifier, offload=True)

    async def authenticate(self, authorization: str | None) -> Principal:
        """Return the principal or raise ``ApiError`` (401 / 503). / Kullanıcıyı döndür veya ApiError fırlat."""
        token = bearer_token(authorization)
        if not self.offload:
            return self.verifier.verify(token)
        kid = self._kid(token)
        if kid is not None and kid in self.known_kids:
            return self.verifier.verify(token)
        principal = await anyio.to_thread.run_sync(self.verifier.verify, token)
        if kid is not None and len(self.known_kids) < MAX_KNOWN_KIDS:
            self.known_kids.add(kid)
        return principal

    @staticmethod
    def _kid(token: str) -> str | None:
        try:
            kid = jwt.get_unverified_header(token).get("kid")
        except jwt.PyJWTError:
            return None
        return str(kid) if kid else None
