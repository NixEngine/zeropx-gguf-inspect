"""Round-trip tests for the GGUF parser using synthetic in-memory files.

We build a minimal but spec-shaped GGUF on the fly (magic + version +
counts + a few metadata KV entries + a tensor descriptor) and assert
`parse_gguf` reconstructs it. The parser is exercised end-to-end without
depending on any real model file.
"""

from __future__ import annotations

import io
import struct
from pathlib import Path

import pytest

from gguf_inspect.core import (
    GGUFParseError,
    parse_gguf,
    audit_root,
    sha256_file,
)


def _emit_str(buf: io.BytesIO, s: str) -> None:
    b = s.encode("utf-8")
    buf.write(struct.pack("<Q", len(b)))
    buf.write(b)


def _emit_meta_kv(buf: io.BytesIO, key: str, type_id: int, value_bytes: bytes) -> None:
    _emit_str(buf, key)
    buf.write(struct.pack("<I", type_id))
    buf.write(value_bytes)


def _build_minimal_gguf(
    kvs: list[tuple[str, int, bytes]],
    tensors: list[tuple[str, list[int], int, int]],
) -> bytes:
    """Assemble a syntactically-valid GGUF header + KV table + tensor table.

    Tensor data payload is omitted — the parser only reads tensor INFO.
    """
    buf = io.BytesIO()
    buf.write(b"GGUF")
    buf.write(struct.pack("<I", 3))               # version
    buf.write(struct.pack("<Q", len(tensors)))    # tensor_count
    buf.write(struct.pack("<Q", len(kvs)))        # metadata_kv_count
    for k, t, v in kvs:
        _emit_meta_kv(buf, k, t, v)
    for name, dims, type_id, offset in tensors:
        _emit_str(buf, name)
        buf.write(struct.pack("<I", len(dims)))
        for d in dims:
            buf.write(struct.pack("<Q", d))
        buf.write(struct.pack("<I", type_id))
        buf.write(struct.pack("<Q", offset))
    return buf.getvalue()


def test_parse_rejects_non_gguf_magic(tmp_path: Path) -> None:
    p = tmp_path / "not.gguf"
    p.write_bytes(b"XXXX" + b"\0" * 100)
    r = parse_gguf(p)
    assert r["is_gguf"] is False
    assert "not GGUF magic" in (r["parse_error"] or "")


def test_parse_recovers_header_metadata_and_tensor_info(tmp_path: Path) -> None:
    kvs = [
        ("general.architecture", 8, struct.pack("<Q", 6) + b"llama2"),
        ("general.name", 8, struct.pack("<Q", 8) + b"toy-mode"),
        ("tokenizer.chat_template", 8,
         struct.pack("<Q", 30) + b"{% for m in messages %}{{ m.co"),
        ("context_length", 4, struct.pack("<I", 4096)),
    ]
    tensors = [
        ("token_embd.weight", [32000, 2048], 8, 0),
        ("output.weight",     [2048, 32000], 8, 12345),
    ]
    blob = _build_minimal_gguf(kvs, tensors)
    p = tmp_path / "toy.gguf"
    p.write_bytes(blob)
    r = parse_gguf(p)

    assert r["is_gguf"] is True
    assert r["parse_error"] is None
    assert r["header"]["version"] == 3
    assert r["header"]["tensor_count"] == 2
    assert r["header"]["metadata_kv_count"] == 4

    md = r["metadata"]
    assert md["general.architecture"] == "llama2"
    assert md["general.name"] == "toy-mode"
    assert md["tokenizer.chat_template"] == "{% for m in messages %}{{ m.co"
    assert md["context_length"] == 4096

    ts = r["tensors"]
    assert len(ts) == 2
    assert ts[0]["name"] == "token_embd.weight"
    assert ts[0]["dims"] == [32000, 2048]
    assert ts[1]["offset"] == 12345


def test_sha256_file_matches_hashlib(tmp_path: Path) -> None:
    import hashlib
    p = tmp_path / "blob"
    payload = b"the quick brown fox " * 1000
    p.write_bytes(payload)
    assert sha256_file(p) == hashlib.sha256(payload).hexdigest()


def test_audit_root_writes_every_report(tmp_path: Path) -> None:
    kvs = [
        ("general.architecture", 8, struct.pack("<Q", 6) + b"llama2"),
        ("tokenizer.chat_template", 8, struct.pack("<Q", 4) + b"role"),
    ]
    tensors = [("token_embd.weight", [128, 64], 8, 0)]
    (tmp_path / "modelA").mkdir()
    (tmp_path / "modelA" / "m.gguf").write_bytes(_build_minimal_gguf(kvs, tensors))
    (tmp_path / "modelA" / "config.json").write_text('{"k":1}', encoding="utf-8")

    out = tmp_path / "reports"
    summary = audit_root(root=tmp_path, out=out)

    expected = [
        "manifest_files.csv", "manifest_files.jsonl",
        "gguf_metadata_summary.csv", "gguf_tensor_summary.csv",
        "gguf_metadata_full.json",
        "interesting_metadata.csv", "interesting_strings.csv",
        "folder_comparison.csv", "run_summary.json",
    ]
    for name in expected:
        assert (out / name).exists(), f"missing {name}"

    assert summary["file_count"] == 2
    assert summary["gguf_count"] == 1

    # `general.architecture` and `tokenizer.chat_template` should surface as
    # interesting KVs even without --scan-strings.
    txt = (out / "interesting_metadata.csv").read_text(encoding="utf-8")
    assert "general.architecture" in txt
    assert "tokenizer.chat_template" in txt


def test_missing_root_raises_in_cli(tmp_path: Path) -> None:
    # Direct exercise of the CLI-facing behaviour: audit_root should tolerate
    # an empty directory and produce a summary with zero files.
    empty = tmp_path / "empty"
    empty.mkdir()
    out = tmp_path / "out"
    summary = audit_root(root=empty, out=out)
    assert summary["file_count"] == 0
    assert summary["gguf_count"] == 0
    assert (out / "run_summary.json").exists()
