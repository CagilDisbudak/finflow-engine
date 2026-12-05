"""Test settings: static RS256 public key and a fixed internal token. / Test ayarları."""

from finflow_common.auth.testing import generate_test_keypair

from account_service.settings import *  # noqa: F403

FINFLOW_JWT_PUBLIC_KEY = generate_test_keypair()[1]
FINFLOW_JWKS_URL = None
FINFLOW_INTERNAL_API_TOKEN = "test-internal-token"
CHAOS_ENABLED = False
OVERDRAFT_LIMITS = {"CHECKING": "0.00", "SAVINGS": "0.00", "WALLET": "0.00"}
