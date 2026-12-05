"""RS256 signing key material: loading, dev auto-generation, JWK + RFC 7638 thumbprint (``kid``).

RS256 imzalama anahtarı: yükleme, geliştirme ortamında otomatik üretim, JWK ve RFC 7638 parmak izi (``kid``).

Lookup order / Arama sırası:
1. ``JWT_PRIVATE_KEY`` (PEM in the environment; ``\\n`` escapes allowed)
2. file ``JWT_PRIVATE_KEY_PATH`` (default ``/keys/jwt_private.pem``)
3. when ``JWT_AUTOGENERATE_KEYS=true`` (development only): generate a 2048-bit key once, file mode 600.

The private key never leaves this module except as the SimpleJWT signing key; it is never logged.
Özel anahtar hiçbir zaman loglanmaz ve yalnızca imzalama için kullanılır.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import stat
import tempfile
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from finflow_common.logging import get_logger

log = get_logger(__name__)

MIN_KEY_BITS = 2048


@dataclass(frozen=True)
class KeyMaterial:
    private_pem: str = field(repr=False)
    public_pem: str
    kid: str
    jwk: dict[str, str]


def b64url_uint(value: int) -> str:
    raw = value.to_bytes(max(1, (value.bit_length() + 7) // 8), "big")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def rfc7638_thumbprint(e: str, n: str) -> str:
    """JWK thumbprint (SHA-256) over the required RSA members in lexicographic order."""
    canonical = json.dumps({"e": e, "kty": "RSA", "n": n}, separators=(",", ":"), sort_keys=True)
    digest = hashlib.sha256(canonical.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def build_key_material(private_pem: str) -> KeyMaterial:
    try:
        key = serialization.load_pem_private_key(private_pem.encode("utf-8"), password=None)
    except (ValueError, TypeError) as exc:
        raise ImproperlyConfigured("JWT private key is not a valid unencrypted PEM key") from exc
    if not isinstance(key, rsa.RSAPrivateKey):
        raise ImproperlyConfigured("JWT private key must be an RSA key (RS256)")
    if key.key_size < MIN_KEY_BITS:
        raise ImproperlyConfigured(f"JWT RSA key must be at least {MIN_KEY_BITS} bits")
    public_key = key.public_key()
    numbers = public_key.public_numbers()
    n, e = b64url_uint(numbers.n), b64url_uint(numbers.e)
    kid = rfc7638_thumbprint(e, n)
    public_pem = public_key.public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode("ascii")
    jwk = {"kty": "RSA", "use": "sig", "alg": "RS256", "kid": kid, "n": n, "e": e}
    return KeyMaterial(private_pem=private_pem, public_pem=public_pem, kid=kid, jwk=jwk)


def _generate_private_pem() -> bytes:
    key = rsa.generate_private_key(public_exponent=65537, key_size=MIN_KEY_BITS)
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )


def generate_key_file(path: Path) -> None:
    """Create the key file exactly once, even when several processes start concurrently.

    Write to a 0600 temp file, then hard-link it into place (atomic, fails if another process won).
    Geçici dosyaya (0600) yazılır, sonra atomik olarak bağlanır; yarışı kaybeden süreç mevcut dosyayı kullanır.
    """
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    pem = _generate_private_pem()
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".jwt_private.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(pem)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_name, 0o600)
        try:
            os.link(tmp_name, path)
            log.warning("jwt_key_generated", path=str(path), note="development auto-generation")
        except FileExistsError:
            log.info("jwt_key_generation_lost_race", path=str(path))
        except OSError:  # pragma: no cover - filesystems without hard links
            try:
                out = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                return
            with os.fdopen(out, "wb") as fh:
                fh.write(pem)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def _read_private_pem() -> str:
    env_pem = (getattr(settings, "JWT_PRIVATE_KEY", "") or "").strip()
    if env_pem:
        return env_pem.replace("\\n", "\n")
    path = Path(settings.JWT_PRIVATE_KEY_PATH)
    if not path.exists():
        if not settings.JWT_AUTOGENERATE_KEYS:
            raise ImproperlyConfigured(
                f"No JWT signing key: set JWT_PRIVATE_KEY, provide {path} or enable JWT_AUTOGENERATE_KEYS (dev)"
            )
        generate_key_file(path)
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o077:
        log.warning("jwt_key_permissions_too_open", path=str(path), mode=oct(mode))
    return path.read_text(encoding="ascii")


@lru_cache(maxsize=1)
def get_key_material() -> KeyMaterial:
    return build_key_material(_read_private_pem())


def jwks_document() -> dict[str, Any]:
    return {"keys": [dict(get_key_material().jwk)]}


def reset_key_cache() -> None:
    """Forget cached keys (tests / key rotation). / Önbellekteki anahtarları unut."""
    get_key_material.cache_clear()
    from users import tokens

    tokens.get_token_backend.cache_clear()


def install_verifier_key() -> bool:
    """Point finflow_common's verifier at this service's own public key.

    finflow_common doğrulayıcısını servisin kendi açık anahtarına yönlendirir. Returns ``False`` when no
    key is available yet (e.g. ``migrate`` before keys exist); the WSGI entry point fails fast in that case.
    """
    from finflow_common import drf_support

    try:
        material = get_key_material()
    except (ImproperlyConfigured, OSError) as exc:
        log.warning("jwt_key_unavailable", error=str(exc))
        return False
    settings.FINFLOW_JWT_PUBLIC_KEY = material.public_pem
    drf_support.get_verifier.cache_clear()
    return True
