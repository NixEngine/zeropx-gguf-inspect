"""Command-line entry point for gguf-inspect."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .core import audit_root
from .report import write_report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="gguf-inspect",
        description=(
            "Static, read-only inspection of GGUF model files. Extracts header, "
            "metadata (chat_template, tokenizer, arch), tensor info, and flags "
            "prompt-injection / template surface for review. Does NOT load the "
            "model or render templates."
        ),
    )
    ap.add_argument("--root", required=True, help="Directory to walk for GGUF and other files")
    ap.add_argument("--out", required=True, help="Directory to write reports into")
    ap.add_argument(
        "--scan-strings",
        action="store_true",
        help="Also scan first 64MB of every file for printable-ASCII strings "
             "matching prompt-injection / interpreter-name patterns (slower)",
    )
    ap.add_argument(
        "--html-report",
        action="store_true",
        help="After scanning, also render report.html (self-contained, adaptive "
             "light/dark theme) summarising the results for reviewers",
    )
    ap.add_argument(
        "--ledger",
        type=Path,
        help="After scanning, append a receipt-chain event recording the scan's "
             "artefact hashes. Requires: pip install zeropx-gguf-inspect[ledger].",
    )
    ap.add_argument(
        "--ledger-tag",
        help="Optional ledger_tag scope for --ledger appends",
    )
    ap.add_argument("--version", action="version", version=f"gguf-inspect {__version__}")
    a = ap.parse_args(argv)

    root = Path(a.root)
    out = Path(a.out)
    if not root.exists():
        print(f"error: --root does not exist: {root}", file=sys.stderr)
        return 2

    summary = audit_root(root=root, out=out, scan_strings_flag=a.scan_strings)
    if a.html_report:
        report_path = write_report(out)
        summary = {**summary, "html_report": str(report_path)}
    if a.ledger is not None:
        try:
            from .ledger_integration import append_scan_to_ledger
        except ImportError as e:
            print(f"error: {e}", file=sys.stderr)
            return 3
        try:
            ledger_entry = append_scan_to_ledger(
                out, a.ledger, tag=a.ledger_tag,
            )
            summary = {
                **summary,
                "ledger_path": str(a.ledger.resolve()),
                "ledger_entry_sha256": ledger_entry["entry_sha256"],
                "ledger_sequence": ledger_entry["sequence"],
            }
        except Exception as e:  # noqa: BLE001
            print(f"error appending to ledger: {type(e).__name__}: {e}", file=sys.stderr)
            return 4
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
