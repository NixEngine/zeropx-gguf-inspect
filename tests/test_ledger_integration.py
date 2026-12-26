"""Tests for the optional receipt-chain integration.

Skips gracefully if `receipt-chain` isn't installed.
"""

from __future__ import annotations

import io
import struct
from pathlib import Path

import pytest

pytest.importorskip(
    "receipt_chain",
    reason="receipt-chain not installed — install with pip install zeropx-gguf-inspect[ledger]",
)

from gguf_inspect.core import audit_root
from gguf_inspect.ledger_integration import append_scan_to_ledger


def _build_minimal_gguf(kvs: list, tensors: list) -> bytes:
    buf = io.BytesIO()
    buf.write(b"GGUF")
    buf.write(struct.pack("<I", 3))
    buf.write(struct.pack("<Q", len(tensors)))
    buf.write(struct.pack("<Q", len(kvs)))
    for k, t, v in kvs:
        b = k.encode("utf-8")
        buf.write(struct.pack("<Q", len(b)))
        buf.write(b)
        buf.write(struct.pack("<I", t))
        buf.write(v)
    for name, dims, type_id, offset in tensors:
        b = name.encode("utf-8")
        buf.write(struct.pack("<Q", len(b)))
        buf.write(b)
        buf.write(struct.pack("<I", len(dims)))
        for d in dims:
            buf.write(struct.pack("<Q", d))
        buf.write(struct.pack("<I", type_id))
        buf.write(struct.pack("<Q", offset))
    return buf.getvalue()


def _run_a_scan(tmp_path: Path) -> Path:
    kvs = [
        ("general.architecture", 8, struct.pack("<Q", 6) + b"llama2"),
        ("general.name", 8, struct.pack("<Q", 3) + b"toy"),
    ]
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "model").mkdir(parents=True, exist_ok=True)
    (tmp_path / "model" / "m.gguf").write_bytes(_build_minimal_gguf(kvs, []))
    out = tmp_path / "reports"
    audit_root(root=tmp_path, out=out)
    return out


def test_append_scan_to_ledger_creates_entry(tmp_path: Path) -> None:
    from receipt_chain import verify_ledger, read_entries

    out = _run_a_scan(tmp_path)
    ledger = tmp_path / "scans.jsonl"
    entry = append_scan_to_ledger(out, ledger, tag="test")

    assert entry["sequence"] == 0
    assert entry["ledger_tag"] == "test"
    ev = entry["event"]
    assert ev["kind"] == "gguf-inspect-scan"
    assert ev["tool"] == "gguf-inspect"
    assert ev["file_count"] == 1
    assert ev["gguf_count"] == 1
    assert "run_summary_sha256" in ev
    assert "metadata_full_sha256" in ev
    assert "manifest_files_sha256" in ev

    # Chain is verifiable
    r = verify_ledger(ledger, tag="test")
    assert r["chain_valid"] is True
    assert r["entry_count"] == 1


def test_append_two_scans_appends_two_entries(tmp_path: Path) -> None:
    from receipt_chain import read_entries

    out1 = _run_a_scan(tmp_path / "s1")
    out2 = _run_a_scan(tmp_path / "s2")

    ledger = tmp_path / "scans.jsonl"
    append_scan_to_ledger(out1, ledger, tag="batch")
    append_scan_to_ledger(out2, ledger, tag="batch")

    entries = read_entries(ledger)
    assert len(entries) == 2
    # Chain link: second entry references first
    assert entries[1]["previous_entry_sha256"] == entries[0]["entry_sha256"]


def test_append_same_scan_twice_is_idempotent(tmp_path: Path) -> None:
    """Re-appending the same scan output must produce the same event_id
    and receipt, so receipt-chain's idempotency kicks in and no duplicate
    entry is written."""
    from receipt_chain import read_entries

    out = _run_a_scan(tmp_path)
    ledger = tmp_path / "scans.jsonl"

    a = append_scan_to_ledger(out, ledger)
    b = append_scan_to_ledger(out, ledger)

    assert a == b
    entries = read_entries(ledger)
    assert len(entries) == 1


def test_extras_merge_into_event(tmp_path: Path) -> None:
    out = _run_a_scan(tmp_path)
    ledger = tmp_path / "scans.jsonl"
    entry = append_scan_to_ledger(
        out, ledger, extras={"reviewer": "junior", "ticket_id": "AUD-2026-08-17-001"}
    )
    assert entry["event"]["reviewer"] == "junior"
    assert entry["event"]["ticket_id"] == "AUD-2026-08-17-001"


def test_report_html_hash_recorded_when_present(tmp_path: Path) -> None:
    from gguf_inspect.report import write_report

    out = _run_a_scan(tmp_path)
    write_report(out)  # emits report.html

    ledger = tmp_path / "scans.jsonl"
    entry = append_scan_to_ledger(out, ledger)
    assert "report_html_sha256" in entry["event"]


def test_report_html_hash_absent_when_no_report(tmp_path: Path) -> None:
    out = _run_a_scan(tmp_path)
    # NO write_report call
    ledger = tmp_path / "scans.jsonl"
    entry = append_scan_to_ledger(out, ledger)
    assert "report_html_sha256" not in entry["event"]


def test_missing_run_summary_raises(tmp_path: Path) -> None:
    # Empty dir — no run_summary.json
    with pytest.raises(FileNotFoundError, match="run_summary.json"):
        append_scan_to_ledger(tmp_path, tmp_path / "l.jsonl")
