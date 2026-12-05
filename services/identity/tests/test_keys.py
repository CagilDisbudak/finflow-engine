"""Signing key loading, dev generation (mode 600), JWK / RFC 7638 thumbprint.

İmzalama anahtarı yükleme, geliştirme ortamında üretim (mod 600), JWK / RFC 7638 parmak izi.
"""

from __future__ import annotations

import stat

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from django.core.exceptions import ImproperlyConfigured
from finflow_common import drf_support

from users import keys


@pytest.fixture
def isolated_keys(settings, tmp_path):
    """Run a test against its own key configuration and restore the suite's key afterwards."""
    settings.JWT_PRIVATE_KEY = ""
    settings.JWT_PRIVATE_KEY_PATH = str(tmp_path / "keys" / "jwt_private.pem")
    settings.JWT_AUTOGENERATE_KEYS = True
    keys.reset_key_cache()
    yield settings
    keys.reset_key_cache()


@pytest.fixture(autouse=True)
def _restore_suite_keys():
    yield
    keys.reset_key_cache()
    keys.install_verifier_key()


def _pem(key) -> str:
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode()


def test_rfc7638_thumbprint_matches_spec_example():
    # RFC 7638 §3.1 example key / RFC 7638 örnek anahtarı
    n = ("0vx7agoebGcQSuuPiLJXZptN9nndrQmbXEps2aiAFbWhM78LhWx4cbbfAAtVT86zwu1RK7aPFFxuhDR1L6tSoc_BJECPebWKRX"
         "jBZCiFV4n3oknjhMstn64tZ_2W-5JsGY4Hc5n9yBXArwl93lqt7_RN5w6Cf0h4QyQ5v-65YGjQR0_FDW2QvzqY368QQMicAtaSqzs8KJZgnYb9"
         "c7d0zgdAZHzu6qMQvRL5hajrn1n91CbOpbISD08qNLyrdkt-bFTWhAI4vMQFh6WeZu0fM4lFd2NcRwr3XPksINHaQ-G_xBniIqbw0Ls1jF44-"
         "csFCur-kEgU8awapJzKnqDKgw")
    assert keys.rfc7638_thumbprint("AQAB", n) == "NzbLsXh8uDCcd-6MNwXF4W_7noWXFZAfHkxZsRGC9Xs"


def test_autogenerates_2048_bit_key_with_mode_600(isolated_keys, tmp_path):
    material = keys.get_key_material()
    path = tmp_path / "keys" / "jwt_private.pem"
    assert path.exists()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    loaded = serialization.load_pem_private_key(path.read_bytes(), password=None)
    assert isinstance(loaded, rsa.RSAPrivateKey)
    assert loaded.key_size == 2048
    assert material.jwk == {"kty": "RSA", "use": "sig", "alg": "RS256", "kid": material.kid,
                            "n": material.jwk["n"], "e": "AQAB"}
    assert "PRIVATE KEY" not in repr(material)  # never leaks via logs/tracebacks

    # Same file on the next start → same kid / Sonraki başlangıçta aynı anahtar
    keys.reset_key_cache()
    assert keys.get_key_material().kid == material.kid


def test_existing_key_file_is_never_overwritten(isolated_keys, tmp_path):
    path = tmp_path / "keys" / "jwt_private.pem"
    path.parent.mkdir(parents=True)
    pem = _pem(rsa.generate_private_key(public_exponent=65537, key_size=2048))
    path.write_text(pem)
    path.chmod(0o600)
    keys.generate_key_file(path)  # simulates a process that lost the creation race
    assert path.read_text() == pem


def test_private_key_from_environment_with_escaped_newlines(isolated_keys, tmp_path):
    pem = _pem(rsa.generate_private_key(public_exponent=65537, key_size=2048))
    isolated_keys.JWT_PRIVATE_KEY = pem.replace("\n", "\\n")
    material = keys.get_key_material()
    assert material.private_pem == pem
    assert not (tmp_path / "keys" / "jwt_private.pem").exists()  # env wins, nothing generated


def test_missing_key_without_autogeneration_fails(isolated_keys):
    isolated_keys.JWT_AUTOGENERATE_KEYS = False
    with pytest.raises(ImproperlyConfigured, match="No JWT signing key"):
        keys.get_key_material()
    assert keys.install_verifier_key() is False


@pytest.mark.parametrize(
    "bad_pem",
    [
        "not a pem",
        _pem(rsa.generate_private_key(public_exponent=65537, key_size=1024)),  # noqa: S505 - weak on purpose
        _pem(ec.generate_private_key(ec.SECP256R1())),
    ],
)
def test_rejects_invalid_weak_or_non_rsa_keys(isolated_keys, bad_pem):
    isolated_keys.JWT_PRIVATE_KEY = bad_pem
    with pytest.raises(ImproperlyConfigured):
        keys.get_key_material()


def test_open_file_permissions_are_reported_but_accepted(isolated_keys, tmp_path):
    path = tmp_path / "keys" / "jwt_private.pem"
    path.parent.mkdir(parents=True)
    path.write_text(_pem(rsa.generate_private_key(public_exponent=65537, key_size=2048)))
    path.chmod(0o644)
    assert keys.get_key_material().kid


def test_install_verifier_key_points_drf_support_at_own_public_key(isolated_keys):
    assert keys.install_verifier_key() is True
    assert keys.get_key_material().public_pem == isolated_keys.FINFLOW_JWT_PUBLIC_KEY
    assert drf_support.get_verifier()._public_key == keys.get_key_material().public_pem
