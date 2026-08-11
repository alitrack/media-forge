"""Tests for mediaforge.generation_log — append-only JSONL generation log."""

import json
import os

import pytest

from mediaforge.generation_log import (
    diff,
    input_hash,
    log_entry,
    read_log,
    resolve_log_path,
    set_verdict,
    summary,
)


def _log_path(tmp_path):
    return str(tmp_path / "gen.log.jsonl")


def test_log_entry_appends_and_returns(tmp_path):
    p = _log_path(tmp_path)
    e = log_entry(
        stage="compose",
        input_hash="sha256:abc",
        prompt="interview style",
        backend="deepseek-chat",
        path=p,
    )
    assert e["id"]
    assert e["timestamp"]
    assert e["stage"] == "compose"
    assert e["verdict"] is None
    # file has exactly one valid line
    lines = open(p, encoding="utf-8").read().splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["id"] == e["id"]


def test_unknown_stage_raises(tmp_path):
    with pytest.raises(ValueError, match="unknown stage"):
        log_entry(stage="nope", path=_log_path(tmp_path))


def test_invalid_verdict_raises(tmp_path):
    with pytest.raises(ValueError, match="unknown verdict"):
        log_entry(stage="compose", verdict="maybe", path=_log_path(tmp_path))


def test_read_log_newest_first_and_limit(tmp_path):
    p = _log_path(tmp_path)
    ids = []
    for i in range(5):
        e = log_entry(stage="compose", backend="deepseek-chat", path=p)
        ids.append(e["id"])
    entries = read_log(path=p)
    assert [e["id"] for e in entries] == list(reversed(ids))
    assert len(read_log(path=p, limit=2)) == 2


def test_read_log_filters(tmp_path):
    p = _log_path(tmp_path)
    a = log_entry(stage="compose", backend="deepseek-chat", path=p)
    b = log_entry(stage="synthesize", backend="edge", path=p)
    c = log_entry(
        stage="render", backend="default", verdict="fail", path=p
    )
    assert [e["id"] for e in read_log(path=p, stage="compose")] == [a["id"]]
    assert [e["id"] for e in read_log(path=p, backend="edge")] == [b["id"]]
    assert [e["id"] for e in read_log(path=p, verdict="fail")] == [c["id"]]
    assert read_log(path=p, stage="render")[0]["output_path"] == ""


def test_read_log_missing_file_returns_empty(tmp_path):
    assert read_log(path=_log_path(tmp_path)) == []


def test_corrupt_line_skipped(tmp_path):
    p = _log_path(tmp_path)
    e = log_entry(stage="compose", backend="x", path=p)
    with open(p, "a", encoding="utf-8") as f:
        f.write("{not json}\n")
    entries = read_log(path=p)
    assert len(entries) == 1
    assert entries[0]["id"] == e["id"]


def test_summary_counts_and_costs(tmp_path):
    p = _log_path(tmp_path)
    log_entry(stage="compose", backend="deepseek-chat", cost_estimate=1.0, path=p)
    log_entry(stage="compose", backend="deepseek-chat", cost_estimate=2.0, path=p)
    log_entry(stage="synthesize", backend="edge", path=p)

    s = summary(path=p, group_by="stage")
    assert s["total_count"] == 3
    assert s["total_cost"] == 3.0
    assert s["groups"]["compose"]["count"] == 2
    assert s["groups"]["compose"]["cost_estimate"] == 3.0
    assert s["groups"]["synthesize"]["count"] == 1

    b = summary(path=p, group_by="backend")
    assert b["groups"]["deepseek-chat"]["count"] == 2
    assert b["groups"]["edge"]["count"] == 1


def test_diff_changed_fields_and_prompt(tmp_path):
    p = _log_path(tmp_path)
    a = log_entry(
        stage="compose",
        prompt="interview style",
        backend="deepseek-chat",
        verdict="fail",
        path=p,
    )
    b = log_entry(
        stage="compose",
        prompt="tutorial style\nlonger line",
        backend="deepseek-chat",
        verdict="pass",
        path=p,
    )
    d = diff(a, b)
    # prompt is reported via prompt_diff, not in changed (full prompt strings can be large)
    assert set(d["changed"].keys()) == {"verdict"}
    assert d["changed"]["verdict"] == ("fail", "pass")
    assert "interview" in d["prompt_diff"]
    assert "tutorial" in d["prompt_diff"]


def test_diff_identical(tmp_path):
    p = _log_path(tmp_path)
    a = log_entry(stage="compose", prompt="same", backend="x", path=p)
    b = log_entry(stage="compose", prompt="same", backend="x", path=p)
    d = diff(a, b)
    assert d["changed"] == {}
    assert d["prompt_diff"] == "(prompt unchanged)"


def test_set_verdict_updates_in_place(tmp_path):
    p = _log_path(tmp_path)
    e = log_entry(stage="compose", backend="x", path=p)
    updated = set_verdict(e["id"], "pass", note="sounds natural", path=p)
    assert updated is not None
    assert updated["verdict"] == "pass"
    assert updated["note"] == "sounds natural"
    # persisted — read back
    entries = read_log(path=p)
    assert entries[0]["verdict"] == "pass"
    assert entries[0]["note"] == "sounds natural"
    # other entries untouched
    e2 = log_entry(stage="synthesize", backend="y", path=p)
    assert read_log(path=p, stage="synthesize")[0]["verdict"] is None


def test_set_verdict_not_found(tmp_path):
    p = _log_path(tmp_path)
    assert set_verdict("nope", "pass", path=p) is None


def test_input_hash_stable_and_distinct():
    h1 = input_hash("hello world")
    h2 = input_hash("hello world")
    h3 = input_hash("hello worlD")
    assert h1 == h2
    assert h1 != h3
    assert h1.startswith("sha256:")


def test_env_override(tmp_path, monkeypatch):
    p = _log_path(tmp_path)
    monkeypatch.setenv("MEDIAFORGE_LOG", p)
    assert resolve_log_path() == p
    e = log_entry(stage="compose", backend="x")
    assert os.path.isfile(p)
    assert read_log()[0]["id"] == e["id"]
    monkeypatch.delenv("MEDIAFORGE_LOG")
    assert resolve_log_path() != p
