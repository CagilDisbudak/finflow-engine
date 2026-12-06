"""Check rendered Kubernetes manifests for names the API server would reject (kubeconform does not check them).

Oluşturulan Kubernetes manifestlerinde API sunucusunun reddedeceği adları denetler (kubeconform denetlemez).

    helm template … | python scripts/check_k8s_names.py
"""

from __future__ import annotations

import re
import sys

import yaml

SUBDOMAIN = re.compile(r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?(\.[a-z0-9]([-a-z0-9]*[a-z0-9])?)*$")  # RFC 1123
LABEL = re.compile(r"^[a-z]([-a-z0-9]*[a-z0-9])?$")  # RFC 1035 – Services, containers
LABEL_KINDS = {"Service"}


def problems(docs: list[dict]) -> list[str]:
    found = []
    for doc in docs:
        name = (doc.get("metadata") or {}).get("name", "")
        kind = doc.get("kind", "?")
        pattern, limit = (LABEL, 63) if kind in LABEL_KINDS else (SUBDOMAIN, 253)
        if not pattern.match(name) or len(name) > limit:
            found.append(f"{kind}/{name}: invalid name")
        spec = (doc.get("spec") or {}).get("template", {}).get("spec", {})
        for c in spec.get("containers", []) + spec.get("initContainers", []):
            if not LABEL.match(c.get("name", "")):
                found.append(f"{kind}/{name}: invalid container name {c.get('name')!r}")
    return found


def main() -> int:
    docs = [d for d in yaml.safe_load_all(sys.stdin) if d]
    found = problems(docs)
    for p in found:
        print(f"INVALID  {p}")
    print(f"{len(docs)} resources, {len(found)} invalid name(s)")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
