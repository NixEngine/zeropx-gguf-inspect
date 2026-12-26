"""Optional HTML report generator.

Reads the artifacts written by `audit_root` and renders a single-file
HTML report suitable for review, screenshot, or print-to-PDF. The
report is self-contained (inline CSS, no external assets) and adapts
to the reader's light/dark theme.
"""

from __future__ import annotations

import csv
import html
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from . import __version__


_STYLE = """
:root {
  --bg: #fafafa; --fg: #1a1a1a; --muted: #666; --line: #e5e5e5;
  --accent: #0a6d3e; --accent-fg: #fff; --danger: #b0341c;
  --code-bg: #f0f0f0; --card-bg: #fff;
  --shadow: 0 1px 3px rgba(0,0,0,0.04);
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0f1113; --fg: #e8e8e8; --muted: #999; --line: #2a2d31;
    --accent: #4ea87a; --accent-fg: #0f1113; --danger: #e8734f;
    --code-bg: #1a1d20; --card-bg: #16191c;
    --shadow: 0 1px 3px rgba(0,0,0,0.3);
  }
}
* { box-sizing: border-box; }
html, body { margin: 0; padding: 0; background: var(--bg); color: var(--fg);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  line-height: 1.5; -webkit-font-smoothing: antialiased; }
main { max-width: 1080px; margin: 0 auto; padding: 2.5rem 1.5rem 4rem; }
header { border-bottom: 1px solid var(--line); padding-bottom: 1rem; margin-bottom: 2rem; }
header h1 { margin: 0 0 0.3rem; font-size: 1.6rem; letter-spacing: -0.01em; }
header .meta { color: var(--muted); font-size: 0.9rem; }
.tag { display: inline-block; padding: 0.2rem 0.6rem; font-size: 0.75rem;
  background: var(--accent); color: var(--accent-fg); border-radius: 999px;
  margin-right: 0.4rem; }
.tag.warn { background: var(--danger); }
.summary { display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
  gap: 0.75rem; margin-bottom: 2rem; }
.summary .stat { background: var(--card-bg); border: 1px solid var(--line);
  border-radius: 6px; padding: 0.75rem 0.9rem; box-shadow: var(--shadow); }
.summary .stat .label { color: var(--muted); font-size: 0.75rem;
  text-transform: uppercase; letter-spacing: 0.05em; }
.summary .stat .value { font-size: 1.35rem; font-weight: 600; margin-top: 0.15rem; }
h2 { font-size: 1.15rem; margin: 2rem 0 0.75rem; letter-spacing: -0.01em; }
table { width: 100%; border-collapse: collapse; font-size: 0.85rem;
  background: var(--card-bg); border: 1px solid var(--line); border-radius: 6px;
  overflow: hidden; box-shadow: var(--shadow); margin-bottom: 1.5rem; }
th, td { text-align: left; padding: 0.5rem 0.7rem; border-bottom: 1px solid var(--line);
  vertical-align: top; }
th { color: var(--muted); font-weight: 500; font-size: 0.78rem;
  text-transform: uppercase; letter-spacing: 0.04em; background: var(--code-bg); }
tr:last-child td { border-bottom: none; }
code { font-family: "SF Mono", Menlo, Monaco, Consolas, monospace;
  background: var(--code-bg); padding: 0.1rem 0.35rem; border-radius: 3px;
  font-size: 0.85em; }
.hash { font-family: "SF Mono", Menlo, Monaco, Consolas, monospace;
  font-size: 0.75em; color: var(--muted); word-break: break-all; }
.notes { background: var(--card-bg); border-left: 3px solid var(--accent);
  padding: 0.75rem 1rem; border-radius: 0 4px 4px 0; margin: 1rem 0;
  font-size: 0.9rem; color: var(--muted); }
.notes strong { color: var(--fg); }
.empty { color: var(--muted); font-style: italic; padding: 1rem 0; }
footer { margin-top: 3rem; padding-top: 1rem; border-top: 1px solid var(--line);
  color: var(--muted); font-size: 0.8rem; }
.pattern-hit { display: inline-block; padding: 0.05rem 0.35rem;
  background: var(--code-bg); border-radius: 3px; margin-right: 0.3rem;
  font-size: 0.75rem; }
.excerpt { max-width: 380px; word-break: break-word; font-family: monospace;
  font-size: 0.75em; color: var(--muted); }
"""


def _h(x: Any) -> str:
    return html.escape(str(x), quote=True)


def _read_summary(out_dir: Path) -> Dict[str, Any]:
    p = out_dir / "run_summary.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def _read_csv_rows(p: Path) -> List[Dict[str, str]]:
    if not p.exists():
        return []
    with p.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _read_meta_full(out_dir: Path) -> Dict[str, Any]:
    p = out_dir / "gguf_metadata_full.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def _fmt_bytes(n: Any) -> str:
    try:
        n = int(n)
    except (TypeError, ValueError):
        return "-"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024:
            return f"{n:.1f} {unit}" if isinstance(n, float) else f"{n} {unit}"
        n /= 1024.0
    return f"{n:.1f} PB"


def render_report(out_dir: Path) -> str:
    """Render an HTML report from the artifacts in `out_dir`.

    Requires `run_summary.json` and any of the CSV files written by
    `audit_root`. Returns the rendered HTML as a str.
    """
    out_dir = Path(out_dir).resolve()
    summary = _read_summary(out_dir)
    meta_rows = _read_csv_rows(out_dir / "gguf_metadata_summary.csv")
    interesting = _read_csv_rows(out_dir / "interesting_metadata.csv")
    strings = _read_csv_rows(out_dir / "interesting_strings.csv")
    folders = _read_csv_rows(out_dir / "folder_comparison.csv")
    meta_full = _read_meta_full(out_dir)

    file_count = summary.get("file_count", "-")
    gguf_count = summary.get("gguf_count", "-")
    scan_strings = summary.get("scan_strings", False)
    root = summary.get("root", "-")
    started = summary.get("started_epoch")
    ended = summary.get("ended_epoch")
    duration = "-"
    if started is not None and ended is not None:
        try:
            duration = f"{float(ended) - float(started):.2f} s"
        except (TypeError, ValueError):
            pass
    ts = "-"
    if ended is not None:
        try:
            ts = datetime.fromtimestamp(float(ended), tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        except (TypeError, ValueError):
            pass

    # ---- rows for gguf table
    gguf_rows = ""
    if meta_rows:
        for row in meta_rows:
            keys_str = row.get("metadata_keys", "").replace("|", ", ")
            keys_short = keys_str if len(keys_str) < 220 else keys_str[:220] + "…"
            parse_err = row.get("parse_error", "").strip()
            status = ("<span class='tag warn'>parse error</span>"
                      if parse_err and parse_err != "None"
                      else "<span class='tag'>ok</span>")
            gguf_rows += (
                "<tr>"
                f"<td>{_h(row.get('relative_path','-'))}</td>"
                f"<td>{status}</td>"
                f"<td>{_h(row.get('version','-'))}</td>"
                f"<td>{_h(row.get('tensor_count','-'))}</td>"
                f"<td>{_h(row.get('metadata_kv_count','-'))}</td>"
                f"<td><span class='excerpt'>{_h(keys_short)}</span></td>"
                "</tr>"
            )

    # ---- rows for interesting metadata (review section)
    interesting_rows = ""
    if interesting:
        for row in interesting:
            excerpt = row.get("value_excerpt", "")
            interesting_rows += (
                "<tr>"
                f"<td>{_h(row.get('relative_path','-'))}</td>"
                f"<td><code>{_h(row.get('key','-'))}</code></td>"
                f"<td>{_h(row.get('type','-'))}</td>"
                f"<td>{'✓' if row.get('key_hit') in ('True','true','1') else '·'}</td>"
                f"<td>{'✓' if row.get('value_hit') in ('True','true','1') else '·'}</td>"
                f"<td><span class='excerpt'>{_h(excerpt)}</span></td>"
                "</tr>"
            )

    # ---- rows for interesting strings (only if scanned)
    string_rows = ""
    if scan_strings and strings:
        for row in strings[:200]:  # cap for report size
            hits = row.get("hits", "")
            hits_html = " ".join(
                f"<span class='pattern-hit'>{_h(h)}</span>" for h in hits.split(";") if h
            )
            string_rows += (
                "<tr>"
                f"<td>{_h(row.get('relative_path','-'))}</td>"
                f"<td>{_h(row.get('byte_offset_approx','-'))}</td>"
                f"<td>{hits_html}</td>"
                f"<td><span class='excerpt'>{_h(row.get('string','')[:400])}</span></td>"
                "</tr>"
            )

    # ---- folders
    folder_rows = ""
    if folders:
        for row in folders:
            folder_rows += (
                "<tr>"
                f"<td>{_h(row.get('folder','-'))}</td>"
                f"<td>{_h(row.get('file_count','-'))}</td>"
                f"<td>{_fmt_bytes(row.get('total_size_bytes','0'))}</td>"
                f"<td>{_h(row.get('gguf_count','-'))}</td>"
                "</tr>"
            )

    empty_notice = "<div class='empty'>None reported.</div>"

    parts = [
        "<!doctype html>",
        "<html lang='en'><head>",
        "<meta charset='utf-8'>",
        "<meta name='viewport' content='width=device-width, initial-scale=1'>",
        f"<title>gguf-inspect report — {ts}</title>",
        f"<style>{_STYLE}</style>",
        "</head><body><main>",
        "<header>",
        f"<h1>gguf-inspect report</h1>",
        f"<div class='meta'>Generated {ts} · Root <code>{_h(root)}</code></div>",
        "</header>",

        "<div class='summary'>",
        f"<div class='stat'><div class='label'>Files scanned</div><div class='value'>{_h(file_count)}</div></div>",
        f"<div class='stat'><div class='label'>GGUF files</div><div class='value'>{_h(gguf_count)}</div></div>",
        f"<div class='stat'><div class='label'>Interesting KVs</div><div class='value'>{_h(len(interesting))}</div></div>",
        f"<div class='stat'><div class='label'>Interesting strings</div><div class='value'>{_h(len(strings) if scan_strings else '-')}</div></div>",
        f"<div class='stat'><div class='label'>Duration</div><div class='value'>{_h(duration)}</div></div>",
        "</div>",

        "<div class='notes'>",
        "<strong>What this report is.</strong> Static binary audit only. ",
        "No model was loaded. No <code>chat_template</code> was rendered. ",
        "No external service was contacted. The counts and highlights below ",
        "are what was read from bytes on disk.",
        "</div>",

        "<h2>GGUF files</h2>",
    ]

    if gguf_rows:
        parts += [
            "<table><thead><tr>",
            "<th>Path</th><th>Status</th><th>Version</th><th>Tensors</th><th>KVs</th><th>Metadata keys</th>",
            "</tr></thead><tbody>",
            gguf_rows,
            "</tbody></table>",
        ]
    else:
        parts.append(empty_notice)

    parts += ["<h2>Interesting metadata (review recommended)</h2>"]
    if interesting_rows:
        parts += [
            "<table><thead><tr>",
            "<th>Path</th><th>Key</th><th>Type</th><th>Key hit</th><th>Value hit</th><th>Value excerpt</th>",
            "</tr></thead><tbody>",
            interesting_rows,
            "</tbody></table>",
        ]
    else:
        parts.append(empty_notice)

    if scan_strings:
        parts += ["<h2>Interesting strings (first 200)</h2>"]
        if string_rows:
            parts += [
                "<table><thead><tr>",
                "<th>Path</th><th>Offset ≈</th><th>Patterns</th><th>String</th>",
                "</tr></thead><tbody>",
                string_rows,
                "</tbody></table>",
            ]
        else:
            parts.append(empty_notice)

    parts += ["<h2>Per-folder rollup</h2>"]
    if folder_rows:
        parts += [
            "<table><thead><tr>",
            "<th>Folder</th><th>Files</th><th>Total size</th><th>GGUFs</th>",
            "</tr></thead><tbody>",
            folder_rows,
            "</tbody></table>",
        ]
    else:
        parts.append(empty_notice)

    parts += [
        "<footer>",
        f"Generated by <code>gguf-inspect v{__version__}</code>. ",
        f"Static binary audit, read-only. Raw artifacts alongside this file: ",
        "<code>manifest_files.csv</code>, <code>gguf_metadata_full.json</code>, ",
        "and the CSVs summarised above.",
        "</footer>",

        "</main></body></html>",
    ]

    return "".join(parts)


def write_report(out_dir: Path, filename: str = "report.html") -> Path:
    """Render the report and write it into `out_dir/<filename>`."""
    out_dir = Path(out_dir).resolve()
    html_text = render_report(out_dir)
    p = out_dir / filename
    p.write_text(html_text, encoding="utf-8", newline="\n")
    return p
