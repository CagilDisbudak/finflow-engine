"""Identity-specific Prometheus metrics. / Kimlik servisine özgü Prometheus metrikleri."""

from __future__ import annotations

from prometheus_client import Counter

LOGIN_ATTEMPTS = Counter("finflow_identity_login_attempts_total", "Login attempts by outcome", ["outcome"])
REGISTRATIONS = Counter("finflow_identity_registrations_total", "Customer self-registrations")
TOKEN_REFRESHES = Counter("finflow_identity_token_refreshes_total", "Refresh-token rotations by outcome",
                          ["outcome"])
ACCOUNT_LOCKOUTS = Counter("finflow_identity_account_lockouts_total", "Accounts locked after failed logins")
