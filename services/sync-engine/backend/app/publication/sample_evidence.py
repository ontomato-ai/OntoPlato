"""Portable observation envelope. SHA-256 binds content, not user identity.

Controlled writers issue observations. Packaged deployments also authenticate
the envelope with a dedicated shared HMAC key; the MAC is not a user signature.
Unknown counts/revisions stay null; a sample is never a statistical proof.
The sync worker ships the same wire verifier (checked by a parity test).
"""

from __future__ import annotations

import hashlib
import hmac
import os
import json
import math
from collections.abc import Mapping

CONTRACT = "sample_evidence/v1"
CONTROLLED = {"persisted_datasource_rows", "live_connector", "controlled_source"}


def _json_value(value):
    # Some connectors return non-finite floats. They are not valid JSON numbers.
    if isinstance(value, float) and not math.isfinite(value):
        return {"$nonfinite_float": str(value)}
    if isinstance(value, Mapping):
        return {str(k): _json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(v) for v in value]
    return value


def digest(value):
    encoded = json.dumps(
        _json_value(value),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
        allow_nan=False,
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


# Production installation provisions one independent random key for the control plane and
# sync workers. A fingerprint is public; it cannot authenticate the issuer by itself.
_KEY_ENV = "ONTOLOGY_SAMPLE_EVIDENCE_HMAC_KEY"
_REQUIRED_ENV = "ONTOLOGY_SAMPLE_EVIDENCE_REQUIRE_HMAC"


def _hmac_key():
    value = os.environ.get(_KEY_ENV, "")
    return value.encode("utf-8") if len(value) >= 32 and not value.startswith("CHANGE_ME") else None


def _signature(key, fingerprint):
    return hmac.new(key, (CONTRACT + ":" + fingerprint).encode("ascii"), hashlib.sha256).hexdigest()


def observation(
    *,
    kind,
    origin,
    subject,
    sources,
    strategy,
    sampled_rows,
    source_rows=None,
    observed_at,
    outcome,
    claim,
    filters=None,
    seed=None,
    sample_hash=None,
):
    data = dict(
        contract=CONTRACT,
        kind=kind,
        origin=origin,
        subject=subject,
        sources=sources,
        sample_strategy=strategy,
        filter=filters,
        seed=seed,
        sampled_rows=sampled_rows,
        source_rows=source_rows,
        coverage=(
            sampled_rows / source_rows
            if source_rows and sampled_rows is not None and sampled_rows <= source_rows
            else None
        ),
        observed_at=str(observed_at),
        outcome=outcome,
        claim=claim,
        sample_hash=sample_hash,
    )
    fingerprint = digest(data)
    envelope = {**data, "evidence_hash": fingerprint}
    key = _hmac_key()
    if key and origin in CONTROLLED:
        envelope["issuer_mac"] = {"alg": "HMAC-SHA256", "value": _signature(key, fingerprint)}
    return envelope


def valid_observation(value, kind):
    if (
        not isinstance(value, Mapping)
        or value.get("contract") != CONTRACT
        or value.get("kind") != kind
    ):
        return False
    required = (
        "origin",
        "subject",
        "outcome",
        "observed_at",
        "claim",
        "sample_strategy",
    )
    if not all(value.get(k) for k in required) or not isinstance(
        value.get("sources"), list
    ):
        return False
    if not all(isinstance(value[k], dict) for k in ("subject", "outcome")):
        return False
    for k in ("sampled_rows", "source_rows"):
        if k not in value or (
            value[k] is not None and (type(value[k]) is not int or value[k] < 0)
        ):
            return False
    if not all(k in value for k in ('coverage', 'filter', 'seed', 'sample_hash')):
        return False
    total, sampled = value['source_rows'], value['sampled_rows']
    coverage = sampled / total if total and sampled is not None and sampled <= total else None
    if isinstance(value['coverage'], bool) or value['coverage'] != coverage:
        return False
    fingerprint = digest({k: v for k, v in value.items() if k not in {"evidence_hash", "issuer_mac"}})
    if value.get("evidence_hash") != fingerprint:
        return False
    key, mac = _hmac_key(), value.get("issuer_mac")
    if key or mac is not None or os.environ.get(_KEY_ENV) or os.environ.get(_REQUIRED_ENV, "").lower() in {"true", "yes", "1"}:
        if not key or not isinstance(mac, dict) or mac.get("alg") != "HMAC-SHA256":
            return False
        signature = mac.get("value")
        return (value.get("origin") in CONTROLLED and isinstance(signature, str) and signature.isascii()
                and hmac.compare_digest(signature, _signature(key, fingerprint)))
    # Only a deployment that did not configure signing can use its local, controlled write path alone.
    return True


def mapping_observation_invalidated(summary):
    """A projection rejected the old observation; an ignore token cannot resurrect its claim."""
    return (isinstance(summary, dict) and summary.get('status') == 'stale'
            and summary.get('reason') in {'source_evidence_unbound', 'source_revision_changed'})


def mapping_outcome(summary):
    return {
        k: summary.get(k)
        for k in (
            "status",
            "reason",
            "total_rows",
            "passed_rows",
            "failed_rows",
            "skipped_rows",
            "sample_insufficient",
            "target_dialect_status",
            "target_dialect_finding",
        )
    } | {
        "source_binding_status": (
            summary["sample_diagnostics"].get("source_binding_status")
            if isinstance(summary.get("sample_diagnostics"), dict)
            else None
        )
    }


_UNSPECIFIED = object()


def mapping_evidence_current(summary, version_id=_UNSPECIFIED):
    if not isinstance(summary, dict):
        return False
    e = summary.get("sample_evidence")
    p = summary.get("sample_provenance")
    if not valid_observation(e, "mapping") or not isinstance(p, dict):
        return False
    total, passed, failed, skipped = (
        summary.get(k, 0)
        for k in ("total_rows", "passed_rows", "failed_rows", "skipped_rows")
    )
    if any(type(n) is not int or n < 0 for n in (total, passed, failed, skipped)):
        return False
    if total != e.get("sampled_rows") or total != passed + skipped + failed:
        return False
    status = summary.get("status")
    if status not in {"passed", "failed", "not_run", "insufficient"}:
        return False
    if (
        (status == "passed" and (not passed or failed))
        or (status == "insufficient" and (not skipped or skipped != total))
        or (status == "not_run" and total)
        or (status == "failed" and not failed)
    ):
        return False
    return (
        e.get("origin") in CONTROLLED
        and p.get("source") == e["origin"]
        and p.get("caller_provided") is False
        and p.get("trusted_for_publish") is True
        and isinstance(e.get("subject"), dict)
        and bool(e["subject"].get("rule_version_id"))
        and isinstance(e.get("sources"), list)
        and bool(e["sources"])
        and e.get("outcome") == mapping_outcome(summary)
        and all(
            isinstance(s, dict) and s.get("schema_hash") and s.get("datasource_id")
            for s in e["sources"]
        )
        and (
            version_id is _UNSPECIFIED
            or (e.get("subject") or {}).get("rule_version_id") == version_id
        )
    )
