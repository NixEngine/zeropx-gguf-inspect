"""Tests for the optional HTML report generator.

Round-trip: build a synthetic GGUF, run `audit_root`, render the
report, assert the rendered HTML contains the expected surface.
"""

from __future__ import annotations

import io
import struct
from pathlib import Path

import pytest

from gguf_inspect.core import audit_root
from gguf_inspect.report import render_report, write_report


def _build_minimal_gguf(kvs: list[tuple[str, int, bytes]], tensors: list[tuple[str, list[int], int, int]]) -> bytes:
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


def _write_scan(tmp_path: Path) -> Path:
    kvs = [
        ("general.architecture", 8, struct.pack("<Q", 6) + b"llama2"),
        ("general.name", 8, struct.pack("<Q", 8) + b"toy-mode"),
        ("tokenizer.chat_template", 8, struct.pack("<Q", 5) + b"role1"),
    ]
    tensors = [("token_embd.weight", [128, 64], 8, 0)]
    (tmp_path / "modelA").mkdir()
    (tmp_path / "modelA" / "m.gguf").write_bytes(_build_minimal_gguf(kvs, tensors))
    out = tmp_path / "reports"
    audit_root(root=tmp_path, out=out)
    return out


def test_render_report_contains_key_surface(tmp_path: Path) -> None:
    out = _write_scan(tmp_path)
    html = render_report(out)

    # Doctype and title
    assert html.startswith("<!doctype html>")
    assert "gguf-inspect report" in html

    # Summary stats
    assert "Files scanned" in html
    assert "GGUF files" in html
    assert "Interesting KVs" in html

    # File table row
    assert "modelA" in html or "m.gguf" in html

    # Interesting metadata surface
    assert "general.architecture" in html
    assert "tokenizer.chat_template" in html

    # Safety note
    assert "No model was loaded" in html
    assert "No <code>chat_template</code> was rendered" in html


def test_write_report_produces_file(tmp_path: Path) -> None:
    out = _write_scan(tmp_path)
    p = write_report(out)
    assert p.exists()
    assert p.name == "report.html"
    assert p.stat().st_size > 1000  # non-trivial content
    assert p.read_text(encoding="utf-8").startswith("<!doctype html>")


def test_render_report_handles_empty_scan(tmp_path: Path) -> None:
    # Empty root -> audit still writes run_summary.json + empty CSVs
    empty = tmp_path / "empty"
    empty.mkdir()
    out = tmp_path / "reports_empty"
    audit_root(root=empty, out=out)
    html = render_report(out)
    assert "None reported." in html
    assert "gguf-inspect report" in html


def test_render_report_html_escapes_hostile_metadata(tmp_path: Path) -> None:
    # Sneak a <script> tag into metadata to prove escaping is honest.
    payload = b"<script>alert(1)</script>"
    kvs = [
        ("general.name", 8, struct.pack("<Q", len(payload)) + payload),
        ("general.architecture", 8, struct.pack("<Q", 6) + b"llama2"),
    ]
    (tmp_path / "model").mkdir()
    (tmp_path / "model" / "m.gguf").write_bytes(_build_minimal_gguf(kvs, []))
    out = tmp_path / "reports"
    audit_root(root=tmp_path, out=out)
    html = render_report(out)
    # If escaping is honest, the literal <script> tag never appears
    assert "<script>alert(1)</script>" not in html
    # But its escaped form must be present (proving it made it into the report)
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
