"""Generate a Linkerd trust anchor and identity issuer (ECDSA P-256) for a local cluster.

Yerel küme için Linkerd güven çapası ve kimlik düzenleyicisi (ECDSA P-256) üretir.

    python scripts/linkerd_certs.py <dir>   → ca.crt, issuer.crt, issuer.key

The trust anchor signs the issuer; the issuer signs a short-lived certificate for every meshed pod, and the proxies
use them for mutual TLS. Development only: production keeps the anchor offline and rotates the issuer (cert-manager).
Geliştirme içindir: üretimde çapa çevrimdışı tutulur, düzenleyici döndürülür.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID


def _ca(name: str, key: ec.EllipticCurvePrivateKey, issuer_name: x509.Name, signer: ec.EllipticCurvePrivateKey,
        days: int, path_length: int) -> x509.Certificate:
    now = datetime.now(UTC)
    return (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)]))
        .issuer_name(issuer_name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=days))
        .add_extension(x509.BasicConstraints(ca=True, path_length=path_length), critical=True)
        .add_extension(x509.KeyUsage(digital_signature=False, content_commitment=False, key_encipherment=False,
                                     data_encipherment=False, key_agreement=False, key_cert_sign=True, crl_sign=True,
                                     encipher_only=False, decipher_only=False), critical=True)
        .sign(signer, hashes.SHA256())
    )


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    root_key, issuer_key = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
    root_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "root.linkerd.cluster.local")])
    root = _ca("root.linkerd.cluster.local", root_key, root_name, root_key, 3650, 1)
    issuer = _ca("identity.linkerd.cluster.local", issuer_key, root.subject, root_key, 365, 0)
    pem = serialization.Encoding.PEM
    (out / "ca.crt").write_bytes(root.public_bytes(pem))
    (out / "issuer.crt").write_bytes(issuer.public_bytes(pem))
    (out / "issuer.key").write_bytes(issuer_key.private_bytes(pem, serialization.PrivateFormat.TraditionalOpenSSL,
                                                              serialization.NoEncryption()))
    print(f"wrote ca.crt, issuer.crt, issuer.key to {out}")


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "."))
