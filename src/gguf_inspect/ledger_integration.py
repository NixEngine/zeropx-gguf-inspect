"""Optional integration with `receipt-chain` for tamper-evident scan logs.

Every `audit_root` run leaves artefacts on disk (`run_summary.json`,
`gguf_metadata_full.json`, the CSVs, and optionally `report.html`).
This module appends ONE event per scan into a receipt-chain ledger so
that a reviewer can prove, months later, exactly which scans were run,
when, and what SHA-256 the artefacts had at the moment they were
written.

The dependency is optional. Install with:

    pip install zeropx-gguf-inspect[ledger]

which pulls in `receipt-chain>=0.2`. Without that extra, importing this
module raises `ImportError` with a hint.

## Event shape

Every scan appends this event to the ledger:

    {
        "event_id":         "gguf-scan-<sha256[:16]>-<ended_utc>",
        "observed_at_utc":  <ISO-8601 of the scan's ended_epoch>,
        "kind":             "gguf-inspect-scan",
        "tool":             "gguf-inspect",
        "tool_version":     "0.2.0",
        "root":             <the --root scanned>,
        "out":              <the --out that received artefacts>,
        "file_count":       <int>,
        "gguf_count":       <int>,
        "scan_strings":     <bool>,
        "run_summary_sha256":    <64-hex of run_summary.json>,
        "metadata_full_sha256":  <64-hex of gguf_metadata_full.json>,
        "manifest_files_sha256": <64-hex of manifest_files.csv>,
        "report_html_sha256":    <64-hex, only if report.html exists>,
        "receipt_sha256":   <auto by receipt-chain>,
    }

The event is idempotent per (root, scan-timestamp) — re-running the
same scan and appending twice produces the same `event_id` and
`receipt_sha256`, so the ledger stays clean.

The event's `receipt_sha256` is receipt-chain's own hash — separate
from the artefact hashes. Together they let a reviewer verify:

1. The scan really ran at time T (event_id encodes T).
2. The artefacts on disk now match what was recorded (compare SHA-256).
3. The ledger entry itself hasn't been tampered with (chain verify).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from . import __version__
from .core import sha256_file


def _iso_from_epoch(epoch: float) -> str:
    return datetime.fromtimestamp(float(epoch), tz=timezone.utc).isoformat()


def append_scan_to_ledger(
    scan_out_dir: Path,
    ledger_path: Path,
    tag: str | None = None,
    extras: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Append a gguf-inspect scan record as a receipt-chain event.

    Reads `scan_out_dir/run_summary.json` for the scan metadata,
    computes SHA-256 of the emitted artefact files, and calls
    `receipt_chain.append_event`. The event is scoped by `tag` if given.
    `extras` is merged verbatim into the event (useful for reviewer
    name, batch id, ticket number, etc.).

    Returns the appended entry dict.
    """
    try:
        from receipt_chain import append_event
    except ImportError as exc:  # noqa: F841
        raise ImportError(
            "receipt-chain is required for the ledger integration. "
            "Install with: pip install zeropx-gguf-inspect[ledger]"
        ) from exc

    scan_out_dir = Path(scan_out_dir).resolve()
    ledger_path = Path(ledger_path).resolve()

    summary_path = scan_out_dir / "run_summary.json"
    if not summary_path.exists():
        raise FileNotFoundError(
            f"run_summary.json not found in {scan_out_dir} — was this an audit_root output?"
        )
    summary = json.loads(summary_path.read_text(encoding="utf-8"))

    ended_epoch = summary.get("ended_epoch")
    if ended_epoch is None:
        raise ValueError("run_summary.json missing 'ended_epoch'")
    observed_at_utc = _iso_from_epoch(ended_epoch)

    run_summary_hash = sha256_file(summary_path)

    event: dict[str, Any] = {
        "event_id": f"gguf-scan-{run_summary_hash[:16]}-{observed_at_utc}",
        "observed_at_utc": observed_at_utc,
        "kind": "gguf-inspect-scan",
        "tool": "gguf-inspect",
        "tool_version": __version__,
        "root": summary.get("root"),
        "out": str(scan_out_dir),
        "file_count": summary.get("file_count"),
        "gguf_count": summary.get("gguf_count"),
        "scan_strings": bool(summary.get("scan_strings", False)),
        "run_summary_sha256": run_summary_hash,
    }

    # Hash each artefact that's actually on disk. Missing files are silently
    # skipped — the walker may have written a subset (e.g. no report.html
    # without --html-report), and we don't want to lie about a hash of a
    # non-existent file.
    for name, event_field in (
        ("gguf_metadata_full.json", "metadata_full_sha256"),
        ("manifest_files.csv", "manifest_files_sha256"),
        ("report.html", "report_html_sha256"),
    ):
        p = scan_out_dir / name
        if p.exists():
            event[event_field] = sha256_file(p)

    if extras:
        # Merge caller-supplied fields last (they can override, e.g. observed_at_utc)
        for k, v in dict(extras).items():
            event[k] = v

    return append_event(ledger_path, event, tag=tag)
