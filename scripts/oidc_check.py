"""Drive a real single sign-on through Dex against the running stack (ADR-0012).

Çalışan sisteme karşı Dex üzerinden gerçek bir tek oturum açmayı uçtan uca sürer.

For each demo user: start (PKCE) → Dex login form → redirect with code → callback → FinFlow tokens → /auth/me.
Also checks that a used state is refused and that a wrong password never reaches FinFlow.
"""

from __future__ import annotations

import os
import re
import sys
from html import unescape
from urllib.parse import parse_qs, urljoin, urlparse

import httpx

GATEWAY = os.getenv("GATEWAY_URL", "http://localhost:8800").rstrip("/")
API = f"{GATEWAY}/api/v1"
REDIRECT = "http://localhost:5173/auth/callback"
PASSWORD = os.getenv("DEMO_USER_PASSWORD", "Demo!Pass2026")
RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}{('  — ' + detail) if detail else ''}", flush=True)
    return ok


def dex_login(authorization_url: str, email: str, password: str) -> httpx.URL | None:
    """Fill in Dex's password form; return the redirect back to FinFlow (not followed). / Dex formunu doldurur."""
    with httpx.Client(follow_redirects=False, timeout=15) as browser:
        r = browser.get(authorization_url)
        for _ in range(5):  # connector selection → local login page
            if r.status_code in (302, 303) and "location" in r.headers:
                target = urljoin(str(r.url), r.headers["location"])
                if target.startswith(REDIRECT):
                    return httpx.URL(target)
                r = browser.get(target)
            else:
                break
        form = re.search(r'<form[^>]*method="post"[^>]*action="([^"]+)"', r.text, re.I)
        action = urljoin(str(r.url), unescape(form.group(1))) if form else str(r.url)
        r = browser.post(action, data={"login": email, "password": password})
        for _ in range(5):
            location = r.headers.get("location")
            if r.status_code not in (302, 303) or not location:
                return None
            target = urljoin(str(r.url), location)
            if target.startswith(REDIRECT):
                return httpx.URL(target)
            r = browser.get(target)
    return None


def sso(email: str, password: str = PASSWORD) -> tuple[httpx.Response | None, dict[str, str]]:
    started = httpx.post(f"{API}/auth/oidc/start", json={"redirect_uri": REDIRECT}, timeout=10)
    started.raise_for_status()
    back = dex_login(started.json()["authorization_url"], email, password)
    if back is None:
        return None, {}
    query = {k: v[0] for k, v in parse_qs(urlparse(str(back)).query).items()}
    callback = httpx.post(f"{API}/auth/oidc/callback", json={"code": query.get("code", ""),
                                                             "state": query.get("state", "")}, timeout=15)
    return callback, query


def main() -> int:
    config = httpx.get(f"{API}/auth/oidc/config", timeout=10).json()
    if not check("single sign-on is enabled", config.get("enabled") is True, str(config)):
        return 1
    for email, role in (("sso.customer@finflow.local", "CUSTOMER"), ("sso.admin@finflow.local", "ADMIN"),
                        ("alice@finflow.local", "CUSTOMER")):
        r, query = sso(email)
        ok = r is not None and r.status_code == 200
        check(f"{email}: Dex login → FinFlow session", ok, f"{r.status_code if r else 'no redirect'}")
        if not ok:
            continue
        body = r.json()
        me = httpx.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {body['tokens']['access']}"}, timeout=10)
        check(f"{email}: /auth/me → role {role}", me.status_code == 200 and me.json().get("email") == email
              and me.json().get("role") == role, f"{me.status_code} {me.json().get('role')}")
        replay = httpx.post(f"{API}/auth/oidc/callback", json=query, timeout=10)
        check(f"{email}: the same code + state cannot be used twice", replay.status_code == 401,
              str(replay.status_code))
    r, _ = sso("sso.customer@finflow.local", "wrong-password")
    check("wrong password at Dex never yields a FinFlow session", r is None)
    failed = [x for x in RESULTS if not x[1]]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} SSO checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
