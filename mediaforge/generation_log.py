"""Generation log — append-only JSONL tracking of MediaForge pipeline runs.

Every compose / synthesize / render call appends one line so iteration
becomes auditable: what changed, which backend was used, what it cost,
which version was accepted and why. Inspired by Higgsfield's production-log
practice (a 137-entry log driving a 473,214-generation film pipeline).

Design:
- Append-only JSONL, one entry per line, flushed per write (crash-safe).
- Default path ~/.mediaforge/generation.log.jsonl; override via the
  MEDIAFORGE_LOG env var or an explicit `path=` argument.
- Verdict updates rewrite the single matching line in place — generation
  records stay append-only, verdict is metadata.
- Thread-safe via a module-level lock (CLI + MCP can run concurrently).

Usage:
    from mediaforge.generation_log import log_entry, read_log, summary

    log_entry(stage="compose", backend="deepseek-chat", prompt="interview style")
    log_entry(stage="synthesize", backend="edge", output_path="/tmp/x.mp3")
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

DEFAULT_LOG_PATH = os.path.expanduser("~/.mediaforge/generation.log.jsonl")
ENV_OVERRIDE = "MEDIAFORGE_LOG"

STAGES = ("ingest", "compose", "synthesize", "render")
VERDICTS = ("pass", "fail", "needs_review")

_LOG_LOCK = threading.Lock()


def _now() -> str:
    # Microsecond precision — rapid successive iterations must sort stably.
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _short_id() -> str:
    return uuid.uuid4().hex[:12]


def input_hash(text: str) -> str:
    """Stable fingerprint of source content (for diff / dedup)."""
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    return f"sha256:{digest}"


def resolve_log_path(path: Optional[str] = None) -> str:
    """Priority: explicit path > MEDIAFORGE_LOG env > default."""
    if path:
        return os.path.abspath(os.path.expanduser(path))
    env = os.environ.get(ENV_OVERRIDE)
    if env:
        return os.path.abspath(os.path.expanduser(env))
    return DEFAULT_LOG_PATH


def log_entry(
    *,
    stage: str,
    input_hash: str = "",
    prompt: str = "",
    backend: str = "",
    model: str = "",
    cost_estimate: Optional[float] = None,
    verdict: Optional[str] = None,
    note: str = "",
    output_path: str = "",
    params: Optional[dict] = None,
    path: Optional[str] = None,
) -> dict:
    """Append one entry to the generation log. Returns the entry dict."""
    if stage not in STAGES:
        raise ValueError(f"unknown stage {stage!r}; expected one of {STAGES}")
    if verdict is not None and verdict not in VERDICTS:
        raise ValueError(
            f"unknown verdict {verdict!r}; expected one of {VERDICTS}"
        )

    entry: dict[str, Any] = {
        "id": _short_id(),
        "timestamp": _now(),
        "stage": stage,
        "input_hash": input_hash,
        "prompt": prompt,
        "backend": backend,
        "model": model,
        "cost_estimate": cost_estimate,
        "verdict": verdict,
        "note": note,
        "output_path": output_path,
    }
    if params:
        entry["params"] = params

    log_path = resolve_log_path(path)
    Path(log_path).parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(entry, ensure_ascii=False)
    with _LOG_LOCK:
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
            f.flush()
    return entry


def _iter_entries(path: str):
    """Yield parsed entries, skipping corrupt lines."""
    if not os.path.isfile(path):
        return
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue


def read_log(
    path: Optional[str] = None,
    stage: Optional[str] = None,
    backend: Optional[str] = None,
    verdict: Optional[str] = None,
    limit: Optional[int] = None,
) -> list[dict]:
    """Read entries newest-first, optionally filtered. `limit` caps the list."""
    log_path = resolve_log_path(path)
    entries = list(_iter_entries(log_path))
    if stage:
        entries = [e for e in entries if e.get("stage") == stage]
    if backend:
        entries = [e for e in entries if e.get("backend") == backend]
    if verdict:
        entries = [e for e in entries if e.get("verdict") == verdict]
    entries.sort(key=lambda e: e.get("timestamp", ""), reverse=True)
    if limit is not None:
        entries = entries[:limit]
    return entries


def summary(
    path: Optional[str] = None,
    group_by: str = "stage",
) -> dict:
    """Aggregate counts and cost estimates, grouped by stage or backend.

    Returns {"groups": {group: {"count": N, "cost_estimate": total, "last": ts}},
             "total_count": N, "total_cost": X}
    """
    if group_by not in ("stage", "backend"):
        raise ValueError("group_by must be 'stage' or 'backend'")
    log_path = resolve_log_path(path)
    groups: dict[str, dict] = {}
    total_count = 0
    total_cost = 0.0
    for e in _iter_entries(log_path):
        key = e.get(group_by) or "(unknown)"
        g = groups.setdefault(
            key, {"count": 0, "cost_estimate": 0.0, "last": ""}
        )
        g["count"] += 1
        cost = e.get("cost_estimate")
        if cost is not None:
            g["cost_estimate"] += cost
            total_cost += cost
        ts = e.get("timestamp", "")
        if ts > g["last"]:
            g["last"] = ts
        total_count += 1
    return {
        "groups": groups,
        "total_count": total_count,
        "total_cost": round(total_cost, 4),
    }


def _prompt_diff(a: str, b: str, width: int = 100) -> str:
    """Line-level unified diff between two prompt strings (best-effort)."""
    if a == b:
        return "(prompt unchanged)"
    import difflib

    diff_lines = [
        line
        for line in difflib.unified_diff(
            a.splitlines(), b.splitlines(), lineterm="", n=0
        )
        if line[:1] in "+-" and not line.startswith(("+++", "---"))
    ]
    if not diff_lines:
        return "(prompt changed, same lines)"
    return "\n".join(diff_lines[:20])


def diff(entry_a: dict, entry_b: dict) -> dict:
    """Compare two entries: field-level changes + prompt diff."""
    keys = [
        "stage",
        "input_hash",
        "backend",
        "model",
        "cost_estimate",
        "verdict",
        "note",
        "output_path",
    ]
    changed: dict[str, tuple[Any, Any]] = {}
    for k in keys:
        va = entry_a.get(k)
        vb = entry_b.get(k)
        if va != vb:
            changed[k] = (va, vb)
    if entry_a.get("params") != entry_b.get("params"):
        changed["params"] = (entry_a.get("params"), entry_b.get("params"))
    return {
        "a": {"id": entry_a.get("id"), "timestamp": entry_a.get("timestamp")},
        "b": {"id": entry_b.get("id"), "timestamp": entry_b.get("timestamp")},
        "changed": changed,
        "prompt_diff": _prompt_diff(
            entry_a.get("prompt", ""), entry_b.get("prompt", "")
        ),
    }


def set_verdict(
    entry_id: str,
    verdict: str,
    note: str = "",
    path: Optional[str] = None,
) -> Optional[dict]:
    """Mark a verdict on an entry (rewrites that line in place).

    Returns the updated entry, or None if the id is not found.
    """
    if verdict not in VERDICTS:
        raise ValueError(f"unknown verdict {verdict!r}; expected one of {VERDICTS}")
    log_path = resolve_log_path(path)
    if not os.path.isfile(log_path):
        return None

    updated: Optional[dict] = None
    with _LOG_LOCK:
        lines = open(log_path, "r", encoding="utf-8").read().splitlines()
        for i, line in enumerate(lines):
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if entry.get("id") == entry_id:
                entry["verdict"] = verdict
                if note:
                    entry["note"] = note
                lines[i] = json.dumps(entry, ensure_ascii=False)
                updated = entry
                break
        if updated is not None:
            with open(log_path, "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
    return updated
