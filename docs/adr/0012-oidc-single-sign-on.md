# ADR-0012: Single sign-on with OpenID Connect / OpenID Connect ile tek oturum açma

* Status: Accepted · Date: 2026-12-06

## Context
FinFlow authenticates with e-mail and password (lockout, PBKDF2, refresh-token rotation). Banks normally put
staff, and often customers, behind a central identity provider for MFA, offboarding, password policy and audit.
The services must keep receiving the FinFlow access token, because every service verifies it locally through the
JWKS (ADR-0004 era). Only the way a user *obtains* that token should change.

## Decision
The identity service acts as an **OIDC relying party** using the Authorization Code flow with PKCE (S256). After a
successful sign-in it issues the usual FinFlow tokens, so nothing downstream changes.

* `POST /auth/oidc/start {redirect_uri}`
  * The redirect URI must be on the allow-list (`OIDC_REDIRECT_URIS`).
  * State, nonce and the PKCE verifier are stored **server-side** (`oidc_login_states`) for 10 minutes. The browser
    only ever sees the S256 challenge.
* `POST /auth/oidc/callback {code, state}`
  * The state is consumed under a row lock and deleted in the same transaction, so a code and state can never be
    replayed.
  * The code is exchanged server-to-server, using the PKCE verifier and the client secret.
  * The ID token is verified: signature against the provider's JWKS, issuer, audience, expiry and nonce.
  * The issuer is the URL the browser sees. Discovery, token and JWKS calls can use an in-cluster address
    (`OIDC_INTERNAL_URL`).
* **Accounts.**
  * `external_identities` links `(issuer, sub)` to a local user.
  * A user who is not linked yet is linked by a **verified** e-mail, or created. A new user is a `CUSTOMER` (with
    profile and `customer.registered`) unless `OIDC_ROLE_MAPPING` names the e-mail.
  * The provider never changes the role of an existing user.
  * Locked and inactive users are refused.
  * Every outcome is audited (`method: oidc`) and counted in the login metric.
* The gateway treats the three endpoints as public auth paths, with per-IP rate limits.
* **Local provider.** Compose runs **Dex** (`ghcr.io/dexidp/dex`, ~20 MB) with static demo users:
  `sso.customer@`, `sso.admin@` (mapped to ADMIN) and `alice@` (linked to the existing demo customer).
* **Helm.** The `oidc.*` values point at any provider (Keycloak, Entra ID, Okta, Dex); the client secret comes from
  `finflow-secrets/oidc-client-secret`.
* **Frontend.** A "Sign in with <provider>" button appears only when SSO is configured. `/auth/callback` exchanges
  the code exactly once, which is safe under React StrictMode.

## Verification
* 12 unit tests use a fake provider that signs real RS256 tokens, so the verification code is real. They cover:
  PKCE and the allow-list, first login and repeat login, single-use state, a forged nonce, wrong audience, wrong
  issuer, an expired token, an unverified e-mail, linking without role changes, role mapping and inactive users.
* `make sso-check` drives a real Dex login form for three users: start, the Dex form, the redirect, the callback,
  `/auth/me`. It also checks that replay is refused and that a wrong password never yields a session: 11/11.
* A Playwright run went from the login page through the button and the Dex form back to the dashboard.

## Consequences
* ✅ Central authentication with no change to service-to-service trust; password login keeps working.
* ⚠️ Logging out of FinFlow does not end the provider session (no RP-initiated logout yet). FinFlow refresh tokens
  stay revocable as before.
* ⚠️ The Dex config is for development only: in-memory storage, a plain-text client secret and static users.

## Türkçe özet
**Akış.**
* Kimlik servisi, PKCE'li Authorization Code akışıyla bir OIDC güvenen tarafıdır. Başarılı girişten sonra
  alışılmış FinFlow jetonlarını üretir; diğer servislerde hiçbir şey değişmez.
* State, nonce ve PKCE doğrulayıcısı sunucuda tutulur ve tek kullanımlıktır.
* Kimlik jetonunun imzası, issuer, audience, süresi ve nonce'u doğrulanır.

**Hesaplar.**
* Yeni kullanıcılar varsayılan olarak müşteri olur.
* Mevcut kullanıcılar doğrulanmış e-postayla bağlanır ve rolleri asla değişmez.

**Ortamlar.**
* Yerelde Dex çalışır.
* Helm ile herhangi bir OIDC sağlayıcısı kullanılabilir.

**Doğrulama.**
* 12 birim testi.
* Gerçek Dex üzerinden 11/11 kontrol.
* Tarayıcıda uçtan uca deneme.
