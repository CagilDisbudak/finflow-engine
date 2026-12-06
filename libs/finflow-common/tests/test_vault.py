"""Vault client: shell export quoting, bootstrap (seed only missing secrets, one policy + token per service).

Vault istemcisi: kabuk dışa aktarma, bootstrap (yalnızca eksik gizli bilgiler, servis başına politika + jeton)."""

import subprocess

from finflow_common import vault


class FakeVault:
    def __init__(self):
        self.secrets, self.policies, self.tokens = {}, {}, []

    def read(self, path):
        return self.secrets.get(path)

    def write(self, path, data):
        self.secrets[path] = dict(data)

    def policy(self, name, hcl):
        self.policies[name] = hcl

    def token(self, policy, display_name):
        self.tokens.append(policy)
        return f"tok-{policy}"


def test_export_lines_survive_the_shell():
    """Values with quotes, $ and spaces come back unchanged after eval. / Değerler eval sonrası değişmez."""
    data = {"DATABASE_URL": "postgresql://u:p'$x y@h/db", "INTERNAL_API_TOKEN": "a\"b", "lower": "ignored"}
    out = subprocess.run(["sh", "-c", vault.export_lines(data) + '\nprintf "%s|%s" "$DATABASE_URL" "$INTERNAL_API_TOKEN"'],
                         capture_output=True, text=True, check=True).stdout
    assert out == "postgresql://u:p'$x y@h/db|a\"b"
    assert "lower" not in vault.export_lines(data)


def test_bootstrap_seeds_missing_secrets_and_isolates_services(tmp_path, monkeypatch):
    monkeypatch.setenv("PAYMENT_DB_PASSWORD", "pw-pay")
    fake = FakeVault()
    fake.secrets["finflow/ledger"] = {"DATABASE_URL": "already-rotated"}
    created = vault.bootstrap(fake, tmp_path)
    assert "finflow/ledger" not in created and fake.secrets["finflow/ledger"] == {"DATABASE_URL": "already-rotated"}
    assert fake.secrets["finflow/payment"]["DATABASE_URL"] == "postgresql+psycopg://payment_svc:pw-pay@postgres:5432/finflow_payment"
    assert "DJANGO_SECRET_KEY" in fake.secrets["finflow/identity"]
    assert "DATABASE_URL" not in fake.secrets["finflow/gateway"]
    assert fake.policies["finflow-payment"] == 'path "secret/data/finflow/payment" { capabilities = ["read"] }\n'
    assert (tmp_path / "payment.token").read_text() == "tok-finflow-payment"
    vault.bootstrap(fake, tmp_path)  # idempotent: existing token files are kept
    assert fake.tokens.count("finflow-payment") == 1
