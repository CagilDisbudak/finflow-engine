"""Schema registry for the event contracts (JSON Schema, Confluent-compatible API – Karapace in compose).

Olay sözleşmeleri için şema kaydı (JSON Schema, Confluent uyumlu API – compose'da Karapace).

* Every catalog entry has one JSON Schema generated from its pydantic model: the envelope with the typed payload.
  Subject = ``finflow.<event_type>.v<schema_version>``; a breaking change therefore needs a new ``schema_version``
  (a new subject), every other change must pass ``BACKWARD_TRANSITIVE`` – consumers on the new schema can read
  every message written with an older one.
* Registered payloads are a *closed* content model (``additionalProperties: false``): producers serialise from the
  model, so they never send unknown fields. That lets the registry accept an added optional field and reject a
  removed one. Forward compatibility is the consumers' job: payload models ignore unknown fields
  (``extra="ignore"``), so an old consumer keeps working when a producer adds a field.
* Karapace 6.2 does not flag removed enum values (checked against the running registry), so :func:`enum_problems`
  adds that rule on top.
* ``contracts/schemas/*.json`` are reviewed snapshots; a unit test fails when they drift from the code and CI
  checks a change against the snapshots of the target branch with the real registry.
* The relay adds ``schema_subject`` / ``schema_id`` headers when ``SCHEMA_REGISTRY_URL`` is set. A registry outage
  never blocks money movement: the headers are then omitted and a warning is logged.

Her katalog girdisinin pydantic modelinden üretilen tek bir JSON Schema'sı vardır. Subject =
``finflow.<event_type>.v<schema_version>``; kırıcı değişiklik yeni ``schema_version`` ister, diğer her değişiklik
``BACKWARD_TRANSITIVE`` kontrolünden geçmelidir. Kayıttaki içerik modeli kapalıdır; ileri uyumluluğu tüketiciler
sağlar (bilinmeyen alanlar yok sayılır). Karapace silinen enum değerlerini yakalamadığı için bu kural eklenir.
``contracts/schemas`` gözden geçirilen anlık görüntülerdir. Kayıt erişilemezse para hareketi durmaz.

    python -m finflow_common.events.registry export [--dir contracts/schemas]
    python -m finflow_common.events.registry check  [--dir contracts/schemas]            # drift
    python -m finflow_common.events.registry compat --baseline <dir> --url <registry>   # PR vs target branch
    python -m finflow_common.events.registry register --url http://schema-registry:8081  # deploy step
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any

import httpx

from finflow_common.events.catalog import EVENT_TYPES, EventSpec
from finflow_common.events.envelope import EventEnvelope
from finflow_common.logging import get_logger

log = get_logger(__name__)

COMPATIBILITY = "BACKWARD_TRANSITIVE"
CONTENT_TYPE = "application/vnd.schemaregistry.v1+json"
DEFAULT_DIR = "contracts/schemas"
DRAFT = "http://json-schema.org/draft-07/schema#"


def subject_for(event_type: str, version: int) -> str:
    return f"finflow.{event_type}.v{version}"


# ------------------------------------------------------------------------------------------------ generation
def _inline_refs(schema: dict[str, Any]) -> dict[str, Any]:
    """Replace local ``#/$defs/X`` references by their definitions (the payload models are not recursive).

    Yerel ``$ref``'leri tanımlarıyla değiştirir; tek parça, taşınabilir bir şema kalır."""
    defs = schema.get("$defs", {})

    def resolve(node: Any, depth: int = 0) -> Any:
        if depth > 32:
            raise ValueError("recursive schema – cannot inline")
        if isinstance(node, dict):
            ref = node.get("$ref")
            if isinstance(ref, str) and ref.startswith("#/$defs/"):
                target = copy.deepcopy(defs[ref.removeprefix("#/$defs/")])
                extra = {k: v for k, v in node.items() if k != "$ref"}
                return resolve({**target, **extra}, depth + 1)
            return {k: resolve(v, depth) for k, v in node.items() if k != "$defs"}
        if isinstance(node, list):
            return [resolve(v, depth) for v in node]
        return node

    return resolve(schema)


def _close(node: Any) -> Any:
    """Mark every object that lists its properties as closed. / Özellikleri listelenen nesneleri kapatır."""
    if isinstance(node, dict):
        out = {k: _close(v) for k, v in node.items()}
        if out.get("type") == "object" and "properties" in out:
            out.setdefault("additionalProperties", False)
        return out
    if isinstance(node, list):
        return [_close(v) for v in node]
    return node


def event_schema(spec: EventSpec) -> dict[str, Any]:
    """The registered JSON Schema of one event type. / Bir olay tipinin kayıtlı JSON Schema'sı."""
    envelope = _inline_refs(EventEnvelope.model_json_schema())
    payload = _close(_inline_refs(spec.model.model_json_schema()))
    envelope["properties"]["payload"] = payload
    envelope["properties"]["event_type"] = {"type": "string", "enum": [spec.event_type], "title": "Event Type"}
    return {
        "$schema": DRAFT,
        "title": spec.event_type,
        "description": spec.description,
        **{k: v for k, v in envelope.items() if k not in {"title", "description"}},
    }


def all_schemas() -> dict[str, dict[str, Any]]:
    return {subject_for(s.event_type, s.version): event_schema(s) for s in EVENT_TYPES.values()}


def _dump(schema: dict[str, Any]) -> str:
    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


# ------------------------------------------------------------------------------------------------- snapshots
def export(directory: Path) -> list[str]:
    directory.mkdir(parents=True, exist_ok=True)
    schemas = all_schemas()
    changed = []
    for subject, schema in schemas.items():
        path = directory / f"{subject}.json"
        text = _dump(schema)
        if not path.exists() or path.read_text() != text:
            path.write_text(text)
            changed.append(subject)
    for stale in directory.glob("*.json"):
        if stale.stem not in schemas:
            stale.unlink()
            changed.append(f"{stale.stem} (removed)")
    return changed


def drift(directory: Path) -> list[str]:
    """Subjects whose snapshot differs from the code. / Anlık görüntüsü koddan farklı olan subject'ler."""
    schemas = all_schemas()
    problems = []
    for subject, schema in schemas.items():
        path = directory / f"{subject}.json"
        if not path.exists():
            problems.append(f"{subject}: snapshot missing")
        elif path.read_text() != _dump(schema):
            problems.append(f"{subject}: snapshot differs from the code")
    problems += [f"{p.stem}: snapshot without a catalog entry" for p in directory.glob("*.json")
                 if p.stem not in schemas]
    return problems


def load_snapshots(directory: Path) -> dict[str, dict[str, Any]]:
    return {p.stem: json.loads(p.read_text()) for p in sorted(directory.glob("*.json"))}


# --------------------------------------------------------------------------------------------- local rules
def enum_problems(old: Any, new: Any, path: str = "$") -> list[str]:
    """Enum values may be added but never removed (a consumer could no longer read old messages).

    Enum değerleri eklenebilir ama silinemez (tüketici eski mesajları okuyamaz hâle gelir)."""
    problems: list[str] = []
    if isinstance(old, dict) and isinstance(new, dict):
        if isinstance(old.get("enum"), list) and isinstance(new.get("enum"), list):
            removed = [v for v in old["enum"] if v not in new["enum"]]
            if removed:
                problems.append(f"{path}: enum values removed {removed}")
        for key in ("properties",):
            for name, sub in (old.get(key) or {}).items():
                if name in (new.get(key) or {}):
                    problems += enum_problems(sub, new[key][name], f"{path}.{name}")
        for key in ("anyOf", "oneOf", "allOf"):
            if isinstance(old.get(key), list) and isinstance(new.get(key), list):
                for i, (a, b) in enumerate(zip(old[key], new[key], strict=False)):
                    problems += enum_problems(a, b, f"{path}[{key}{i}]")
        if isinstance(old.get("items"), dict) and isinstance(new.get("items"), dict):
            problems += enum_problems(old["items"], new["items"], f"{path}[]")
    return problems


# ------------------------------------------------------------------------------------------------- client
class RegistryClient:
    """Minimal Confluent Schema Registry API client. / Asgari Confluent Schema Registry API istemcisi."""

    def __init__(self, url: str, timeout: float = 5.0) -> None:
        self.url = url.rstrip("/")
        self._http = httpx.Client(timeout=timeout, headers={"Content-Type": CONTENT_TYPE, "Accept": CONTENT_TYPE})

    def wait_ready(self, retries: int = 30, delay: float = 2.0) -> None:
        """Wait until the registry has read its ``_schemas`` topic and knows its primary (writes go there).

        Kayıt ``_schemas`` topic'ini okuyup birincil düğümü bilene kadar bekler (yazmalar oraya gider)."""
        for attempt in range(retries):
            try:
                r = self._http.get(f"{self.url}/_health")
                if r.status_code == 404:  # not Karapace (e.g. Confluent): readable subjects are enough
                    self._http.get(f"{self.url}/subjects").raise_for_status()
                    return
                r.raise_for_status()
                status = r.json().get("status", {})
                if status.get("schema_registry_ready") and status.get("schema_registry_primary_url"):
                    return
                raise httpx.HTTPError(f"starting: {status}")
            except httpx.HTTPError as exc:
                if attempt == retries - 1:
                    raise
                print(f"registry not ready ({str(exc)[:120]}); retrying", flush=True)
                time.sleep(delay)

    def _send(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        """One request, retried on timeouts and 5xx (a fresh primary may still be electing). / Yeniden denemeli."""
        for attempt in range(5):
            try:
                r = self._http.request(method, f"{self.url}{path}", **kwargs)
                if r.status_code < 500:
                    return r
            except httpx.TransportError:
                if attempt == 4:
                    raise
            time.sleep(1.0 + attempt)
        return r

    def _body(self, schema: dict[str, Any]) -> dict[str, Any]:
        return {"schemaType": "JSON", "schema": json.dumps(schema, sort_keys=True)}

    def set_compatibility(self, subject: str, level: str = COMPATIBILITY) -> None:
        self._send("PUT", f"/config/{subject}", json={"compatibility": level}).raise_for_status()

    def latest(self, subject: str) -> dict[str, Any] | None:
        r = self._send("GET", f"/subjects/{subject}/versions/latest")
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return json.loads(r.json()["schema"])

    def check(self, subject: str, schema: dict[str, Any]) -> list[str]:
        """Incompatibilities against every registered version ([] = compatible or a new subject)."""
        r = self._send("POST", f"/compatibility/subjects/{subject}/versions/latest?verbose=true",
                       json=self._body(schema))
        if r.status_code == 404:
            return []
        r.raise_for_status()
        body = r.json()
        return [] if body.get("is_compatible") else list(body.get("messages") or ["incompatible"])

    def register(self, subject: str, schema: dict[str, Any]) -> int:
        r = self._send("POST", f"/subjects/{subject}/versions", json=self._body(schema))
        if r.status_code == 409:
            raise ValueError(f"{subject}: incompatible – {r.json().get('message')}")
        r.raise_for_status()
        return int(r.json()["id"])

    def lookup(self, subject: str, schema: dict[str, Any]) -> int | None:
        r = self._http.post(f"{self.url}/subjects/{subject}", json=self._body(schema))
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return int(r.json()["id"])

    def delete_subject(self, subject: str) -> None:
        """Soft + permanent delete (tests, cleanup). / Yumuşak + kalıcı silme (testler, temizlik)."""
        self._send("DELETE", f"/subjects/{subject}")
        self._send("DELETE", f"/subjects/{subject}?permanent=true")

    def close(self) -> None:
        self._http.close()


def register_all(
    client: RegistryClient, schemas: dict[str, dict[str, Any]], *, dry_run: bool = False
) -> tuple[dict[str, int], list[str]]:
    """Check every schema (registry + enum rule) and register the compatible ones (``dry_run``: check only).

    Her şemayı kontrol eder (kayıt + enum kuralı) ve uyumlu olanları kaydeder (``dry_run``: yalnızca kontrol)."""
    ids: dict[str, int] = {}
    problems: list[str] = []
    for subject, schema in schemas.items():
        if not dry_run:
            client.set_compatibility(subject)
        latest = client.latest(subject)
        found = client.check(subject, schema) + (enum_problems(latest, schema) if latest else [])
        if found:
            problems += [f"{subject}: {p}" for p in found]
            continue
        if not dry_run:
            ids[subject] = client.register(subject, schema)
    return ids, problems


# ------------------------------------------------------------------------------------- relay headers
class _SchemaIds:
    """Cached subject → schema id lookups for message headers. / Mesaj başlıkları için önbellekli kimlikler."""

    RETRY_AFTER = 60.0

    def __init__(self) -> None:
        self._ids: dict[str, int] = {}
        self._failed_until: dict[str, float] = {}
        self._client: RegistryClient | None = None
        self._url: str | None = None
        self._lock = threading.Lock()

    def headers(self, envelope: EventEnvelope) -> list[tuple[str, bytes]]:
        url = os.getenv("SCHEMA_REGISTRY_URL", "").strip()
        spec = EVENT_TYPES.get(envelope.event_type)
        if not url or spec is None or envelope.schema_version != spec.version:
            return []
        subject = subject_for(spec.event_type, spec.version)
        schema_id = self._id(url, subject, spec)
        if schema_id is None:
            return [("schema_subject", subject.encode())]
        return [("schema_subject", subject.encode()), ("schema_id", str(schema_id).encode())]

    def _id(self, url: str, subject: str, spec: EventSpec) -> int | None:
        with self._lock:
            if subject in self._ids:
                return self._ids[subject]
            if self._failed_until.get(subject, 0) > time.monotonic():
                return None
            if self._client is None or self._url != url:
                self._client, self._url = RegistryClient(url, timeout=1.0), url
            try:
                found = self._client.lookup(subject, event_schema(spec))
            except Exception as exc:  # never block publishing / yayını asla engelleme
                found = None
                log.warning("schema_registry_unavailable", subject=subject, error=str(exc)[:200])
            if found is None:
                self._failed_until[subject] = time.monotonic() + self.RETRY_AFTER
            else:
                self._ids[subject] = found
            return found

    def reset(self) -> None:
        with self._lock:
            self._ids.clear()
            self._failed_until.clear()


_IDS = _SchemaIds()


def schema_headers(envelope: EventEnvelope) -> list[tuple[str, bytes]]:
    return _IDS.headers(envelope)


# ---------------------------------------------------------------------------------------------------- CLI
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("export", "check"):
        p = sub.add_parser(name)
        p.add_argument("--dir", default=DEFAULT_DIR)
    p = sub.add_parser("compat", help="check the snapshots in --dir against --baseline with a (fresh) registry")
    p.add_argument("--dir", default=DEFAULT_DIR)
    p.add_argument("--baseline", required=True)
    p = sub.add_parser("register", help="register the schemas of the running code (deploy step)")
    for name in ("compat", "register"):
        sub.choices[name].add_argument("--url", default=os.getenv("SCHEMA_REGISTRY_URL", "http://localhost:18081"))
        sub.choices[name].add_argument("--retries", type=int, default=30)
    args = parser.parse_args(argv)

    if args.cmd == "export":
        changed = export(Path(args.dir))
        print("\n".join(changed) if changed else "schemas up to date / şemalar güncel")
        return 0
    if args.cmd == "check":
        problems = drift(Path(args.dir))
        for p in problems:
            print(f"DRIFT  {p}")
        if problems:
            print("run `make schemas` and commit the result / `make schemas` çalıştırıp sonucu commit edin")
        return 1 if problems else 0

    client = RegistryClient(args.url)
    client.wait_ready(args.retries)
    if args.cmd == "compat":
        baseline = load_snapshots(Path(args.baseline))
        for subject, schema in baseline.items():
            client.set_compatibility(subject)
            client.register(subject, schema)
        _, problems = register_all(client, load_snapshots(Path(args.dir)), dry_run=True)
        for p in problems:
            print(f"INCOMPATIBLE  {p}")
        print(f"{len(problems)} incompatible change(s) against {len(baseline)} baseline subject(s)")
        return 1 if problems else 0

    ids, problems = register_all(client, all_schemas())
    for p in problems:
        print(f"INCOMPATIBLE  {p}")
    print(f"registered {len(ids)} subject(s), {len(problems)} rejected")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
