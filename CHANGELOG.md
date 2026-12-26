# Changelog

## 0.3.0 — 2026-08-17

- New `ledger_integration` module (optional, requires `receipt-chain`):
  cross-package composition that appends every scan's artefact hashes
  to an append-only tamper-evident ledger. Ships with a `[ledger]`
  extras_require so gguf-inspect's default install stays zero-dep.
- `append_scan_to_ledger(scan_out_dir, ledger_path, tag=None, extras=None)`
  reads `run_summary.json`, computes SHA-256 of `gguf_metadata_full.json`,
  `manifest_files.csv`, and `report.html` (if present), and calls
  `receipt_chain.append_event`. Event is idempotent per scan output.
- CLI: new `--ledger PATH [--ledger-tag TAG]` flags that trigger the
  append automatically after a successful scan. The returned summary
  JSON gains `ledger_path`, `ledger_entry_sha256`, `ledger_sequence`.
- 7 new tests (`test_ledger_integration.py`) covering: entry creation,
  chain-linked two-scan append, per-scan idempotency, extras merge,
  report.html hash presence/absence, missing-run-summary error. Full
  suite: 16 passing (was 9). Tests skip cleanly if `receipt-chain`
  isn't installed.

## 0.2.0 — 2026-08-17

- New `report` module: `render_report(out_dir)` and `write_report(out_dir)`
  produce a single self-contained HTML report from the artifacts written by
  `audit_root`. Adaptive light/dark theme, inline CSS only, no external
  assets. Suitable for review, screenshot, or print-to-PDF.
- New `--html-report` CLI flag: after scanning, also write `report.html`
  into `--out`.
- Report content: header with generated-at timestamp and root, five-stat
  summary block, safety note (never rendered, never loaded, never called
  home), GGUF files table with parse status, interesting-metadata table,
  optional strings table (first 200 hits, only with `--scan-strings`),
  per-folder rollup, versioned footer.
- Report HTML-escapes every user-controlled string (metadata values,
  paths) — a hostile `<script>` payload in `general.name` shows up as
  literal text, not executed markup. Test covers this.
- 4 new tests (`test_report.py`), all passing. Total suite: 9/9.
- Replaced `datetime.utcfromtimestamp()` (deprecated) with tz-aware
  `datetime.fromtimestamp(..., tz=timezone.utc)`.

## 0.1.0 — 2026-08-17

Initial public release.

- Streaming GGUF header + KV metadata + tensor info parser (pure stdlib).
- `audit_root` walker: SHA-256 manifest of every file, full parse of every
  `*.gguf` under a root, per-folder rollup.
- Interesting-metadata filter (patterns for arch, chat_template, tokenizer,
  rope, expert, ffn, context_length).
- Opt-in first-64MB string scan (`--scan-strings`) with a default lexicon
  covering prompt-injection markers and interpreter names.
- CSV + JSONL + JSON outputs; single-file `run_summary.json` per invocation.
- CLI: `gguf-inspect --root DIR --out DIR [--scan-strings]`.
- 100% read-only: no model loading, no `chat_template` rendering, no
  network.
- Test suite: synthetic round-trip parse, SHA-256, full-tree audit.
