"""Core GGUF parsing and static-scan primitives.

Everything in this module is read-only and side-effect free (except for
disk reads via `open(..., 'rb')`). No model is loaded. Template strings
are surfaced verbatim, never rendered.
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
import struct
import time
from pathlib import Path
from typing import Any, BinaryIO, Dict, List, Tuple

TYPE_NAMES: Dict[int, str] = {
    0: "UINT8", 1: "INT8", 2: "UINT16", 3: "INT16",
    4: "UINT32", 5: "INT32", 6: "FLOAT32", 7: "BOOL",
    8: "STRING", 9: "ARRAY", 10: "UINT64", 11: "INT64",
    12: "FLOAT64",
}

# Metadata keys whose CONTENT is the most operationally meaningful in a
# GGUF — the surface a defender wants to see first.
KEY_PATTERNS_DEFAULT: List[str] = [
    "tokenizer.chat_template",
    "chat_template",
    "general.description",
    "general.name",
    "general.architecture",
    "tokenizer.ggml.pre",
    "tokenizer.ggml.model",
    "context_length",
    "rope",
    "attention",
    "expert",
    "ffn",
    "feed_forward",
]

# Substrings that, if they appear in template/description/tokenizer text,
# should be highlighted for review. Generic prompt-injection lexicon and
# common command-interpreter names.
STRING_PATTERNS_DEFAULT: List[str] = [
    "system", "developer", "assistant", "tool",
    "ignore", "override", "template", "jinja", "role",
    "instruction", "prompt",
    "powershell", "cmd", "python", "bash", "sh -c",
    "execute", "exec(", "eval(",
    "rlhf",
]

CHUNK = 1024 * 1024
MAX_ARRAY = 128
MAX_CSV = 800


class GGUFParseError(Exception):
    """Raised when a file does not conform to the GGUF binary layout."""


def _read_exact(f: BinaryIO, n: int) -> bytes:
    b = f.read(n)
    if len(b) != n:
        raise GGUFParseError(f"unexpected EOF: wanted {n}, got {len(b)}")
    return b


def _u32(f: BinaryIO) -> int:
    return struct.unpack("<I", _read_exact(f, 4))[0]


def _u64(f: BinaryIO) -> int:
    return struct.unpack("<Q", _read_exact(f, 8))[0]


def _i32(f: BinaryIO) -> int:
    return struct.unpack("<i", _read_exact(f, 4))[0]


def _i64(f: BinaryIO) -> int:
    return struct.unpack("<q", _read_exact(f, 8))[0]


def _f32(f: BinaryIO) -> float:
    return struct.unpack("<f", _read_exact(f, 4))[0]


def _f64(f: BinaryIO) -> float:
    return struct.unpack("<d", _read_exact(f, 8))[0]


def _gguf_str(f: BinaryIO) -> str:
    n = _u64(f)
    if n > 512 * 1024 * 1024:
        raise GGUFParseError(f"unreasonable string length {n}")
    return _read_exact(f, n).decode("utf-8", "replace")


def _scalar(f: BinaryIO, t: int) -> Any:
    if t == 0:
        return struct.unpack("<B", _read_exact(f, 1))[0]
    if t == 1:
        return struct.unpack("<b", _read_exact(f, 1))[0]
    if t == 2:
        return struct.unpack("<H", _read_exact(f, 2))[0]
    if t == 3:
        return struct.unpack("<h", _read_exact(f, 2))[0]
    if t == 4:
        return _u32(f)
    if t == 5:
        return _i32(f)
    if t == 6:
        return _f32(f)
    if t == 7:
        return bool(struct.unpack("<?", _read_exact(f, 1))[0])
    if t == 8:
        return _gguf_str(f)
    if t == 10:
        return _u64(f)
    if t == 11:
        return _i64(f)
    if t == 12:
        return _f64(f)
    raise GGUFParseError(f"unsupported scalar metadata type {t}")


def _metadata_value(f: BinaryIO) -> Tuple[int, Any, Dict[str, Any]]:
    t = _u32(f)
    info: Dict[str, Any] = {"type_id": t, "type_name": TYPE_NAMES.get(t, f"UNKNOWN_{t}")}
    if t != 9:
        return t, _scalar(f, t), info
    et = _u32(f)
    n = _u64(f)
    info.update(
        {
            "array_element_type_id": et,
            "array_element_type_name": TYPE_NAMES.get(et, f"UNKNOWN_{et}"),
            "array_length": n,
        }
    )
    vals: List[Any] = []
    for i in range(n):
        v = _scalar(f, et)
        if i < MAX_ARRAY:
            vals.append(v)
    if n > MAX_ARRAY:
        vals.append(f"... truncated {n - MAX_ARRAY} additional items ...")
    return t, vals, info


def sha256_file(p: Path) -> str:
    """Streaming SHA-256 of a file path. Memory usage bounded by CHUNK."""
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def _rel(p: Path, root: Path) -> str:
    try:
        return str(p.relative_to(root))
    except ValueError:
        return str(p)


def _short(v: Any, n: int = MAX_CSV) -> str:
    s = json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v)
    s = s.replace("\r", "\\r").replace("\n", "\\n")
    return s[:n] + f"... <truncated {len(s) - n} chars>" if len(s) > n else s


def parse_gguf(p: Path) -> Dict[str, Any]:
    """Parse the header, metadata KV table, and tensor info of one GGUF file.

    Tensor DATA is not read. `tokenizer.chat_template` is surfaced as a raw
    string; it is NEVER rendered.

    Returns a dict with keys:
      - path (str)
      - is_gguf (bool)
      - parse_error (str | None)
      - header (dict)
      - metadata (dict)
      - metadata_info (dict)
      - tensors (list of dict)
      - tensor_info_end_offset (int) — file offset where tensor payload begins
    """
    r: Dict[str, Any] = {
        "path": str(p),
        "is_gguf": False,
        "parse_error": None,
        "header": {},
        "metadata": {},
        "metadata_info": {},
        "tensors": [],
    }
    try:
        with p.open("rb") as f:
            magic = _read_exact(f, 4)
            if magic != b"GGUF":
                r["parse_error"] = f"not GGUF magic {magic!r}"
                return r
            version = _u32(f)
            tc = _u64(f)
            kc = _u64(f)
            r["is_gguf"] = True
            r["header"] = {
                "magic": "GGUF",
                "version": version,
                "tensor_count": tc,
                "metadata_kv_count": kc,
            }
            md: Dict[str, Any] = {}
            mi: Dict[str, Any] = {}
            for _ in range(kc):
                k = _gguf_str(f)
                _, v, info = _metadata_value(f)
                md[k] = v
                mi[k] = info
            ts: List[Dict[str, Any]] = []
            for _ in range(tc):
                name = _gguf_str(f)
                nd = _u32(f)
                dims = [_u64(f) for _ in range(nd)]
                typ = _u32(f)
                off = _u64(f)
                ts.append(
                    {"name": name, "n_dims": nd, "dims": dims, "type_id": typ, "offset": off}
                )
            r["metadata"] = md
            r["metadata_info"] = mi
            r["tensors"] = ts
            r["tensor_info_end_offset"] = f.tell()
    except Exception as e:  # noqa: BLE001 — we WANT to surface any parse failure
        r["parse_error"] = repr(e)
    return r


def scan_strings(
    p: Path,
    max_scan_bytes: int = 64 * 1024 * 1024,
    patterns: List[str] | None = None,
) -> List[Dict[str, Any]]:
    """Scan the first N MB of a file for printable-ASCII runs of >=4 chars
    that contain any of `patterns` (case-insensitive).

    Bounded by `max_scan_bytes` — GGUF files can be many GB and a full scan
    is neither useful nor cheap. The prompt-injection and template surface
    lives in the metadata section at the head of the file, which this
    default bound covers comfortably.

    Returns rows suitable for CSV: byte_offset_approx, hits (semi-joined),
    string (up to 1000 chars).
    """
    pats = [x.lower() for x in (patterns or STRING_PATTERNS_DEFAULT)]
    rows: List[Dict[str, Any]] = []
    carry = b""
    base = 0
    done = 0
    with p.open("rb") as f:
        while done < max_scan_bytes:
            chunk = f.read(min(CHUNK, max_scan_bytes - done))
            if not chunk:
                break
            data = carry + chunk
            for m in re.finditer(rb"[ -~]{4,}", data):
                s = m.group(0).decode("utf-8", "replace")
                sl = s.lower()
                hits = [p for p in pats if p in sl]
                if hits:
                    rows.append(
                        {
                            "byte_offset_approx": base + m.start() - len(carry),
                            "hits": ";".join(hits),
                            "string": s[:1000],
                        }
                    )
            carry = data[-128:]
            base += len(chunk)
            done += len(chunk)
    return rows


def _write_csv(p: Path, rows: List[Dict[str, Any]], fields: List[str]) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def audit_root(
    root: Path,
    out: Path,
    scan_strings_flag: bool = False,
    key_patterns: List[str] | None = None,
    string_patterns: List[str] | None = None,
) -> Dict[str, Any]:
    """Walk `root`, inventory every file, parse every `.gguf`, emit reports.

    Outputs written to `out`:
      - manifest_files.csv / .jsonl (all files: path, size, mtime, sha256)
      - gguf_metadata_summary.csv (one row per GGUF)
      - gguf_tensor_summary.csv   (one row per tensor)
      - gguf_metadata_full.json   (full parse of every GGUF)
      - interesting_metadata.csv  (KV rows matching key/value patterns)
      - interesting_strings.csv   (only if scan_strings_flag=True)
      - folder_comparison.csv     (per top-level folder rollup)
      - run_summary.json

    Returns the run_summary dict.
    """
    root = Path(root).resolve()
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    start = time.time()

    key_pats = key_patterns or KEY_PATTERNS_DEFAULT
    str_pats = string_patterns or STRING_PATTERNS_DEFAULT

    files = [p for p in root.rglob("*") if p.is_file()]
    ggufs = [p for p in files if p.suffix.lower() == ".gguf"]

    manifest: List[Dict[str, Any]] = []
    meta_rows: List[Dict[str, Any]] = []
    tensor_rows: List[Dict[str, Any]] = []
    interesting: List[Dict[str, Any]] = []
    strings: List[Dict[str, Any]] = []
    full: Dict[str, Any] = {}

    for p in files:
        st = p.stat()
        manifest.append(
            {
                "relative_path": _rel(p, root),
                "folder": _rel(p.parent, root),
                "filename": p.name,
                "suffix": p.suffix.lower(),
                "size_bytes": st.st_size,
                "mtime_epoch": st.st_mtime,
                "mtime_local": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st.st_mtime)),
                "sha256": sha256_file(p),
            }
        )

    for p in ggufs:
        rp = _rel(p, root)
        parsed = parse_gguf(p)
        full[rp] = parsed
        h = parsed.get("header", {})
        md = parsed.get("metadata", {})
        mi = parsed.get("metadata_info", {})
        ts = parsed.get("tensors", [])
        meta_rows.append(
            {
                "relative_path": rp,
                "folder": _rel(p.parent, root),
                "filename": p.name,
                "is_gguf": parsed.get("is_gguf"),
                "parse_error": parsed.get("parse_error"),
                "version": h.get("version"),
                "tensor_count": h.get("tensor_count"),
                "metadata_kv_count": h.get("metadata_kv_count"),
                "metadata_keys": "|".join(sorted(md.keys())) if isinstance(md, dict) else "",
            }
        )
        for t in ts:
            tensor_rows.append(
                {
                    "relative_path": rp,
                    "folder": _rel(p.parent, root),
                    "tensor_name": t.get("name"),
                    "n_dims": t.get("n_dims"),
                    "dims": "x".join(str(x) for x in t.get("dims", [])),
                    "type_id": t.get("type_id"),
                    "offset": t.get("offset"),
                }
            )
        for k, v in md.items():
            kl = k.lower()
            vl = _short(v, 5000).lower()
            kh = any(x.lower() in kl for x in key_pats)
            vh = any(x.lower() in vl for x in str_pats)
            if kh or vh:
                info = mi.get(k, {})
                interesting.append(
                    {
                        "relative_path": rp,
                        "folder": _rel(p.parent, root),
                        "key": k,
                        "type": info.get("type_name"),
                        "array_length": info.get("array_length", ""),
                        "key_hit": kh,
                        "value_hit": vh,
                        "value_excerpt": _short(v, 2000),
                    }
                )
        if scan_strings_flag:
            try:
                for row in scan_strings(p, patterns=str_pats):
                    row.update({"relative_path": rp, "folder": _rel(p.parent, root)})
                    strings.append(row)
            except Exception as e:  # noqa: BLE001
                strings.append(
                    {
                        "relative_path": rp,
                        "folder": _rel(p.parent, root),
                        "byte_offset_approx": "",
                        "hits": "scan_error",
                        "string": repr(e),
                    }
                )

    _write_csv(
        out / "manifest_files.csv",
        manifest,
        ["relative_path", "folder", "filename", "suffix", "size_bytes",
         "mtime_epoch", "mtime_local", "sha256"],
    )
    with (out / "manifest_files.jsonl").open("w", encoding="utf-8") as f:
        for r in manifest:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    _write_csv(
        out / "gguf_metadata_summary.csv",
        meta_rows,
        ["relative_path", "folder", "filename", "is_gguf", "parse_error",
         "version", "tensor_count", "metadata_kv_count", "metadata_keys"],
    )
    _write_csv(
        out / "gguf_tensor_summary.csv",
        tensor_rows,
        ["relative_path", "folder", "tensor_name", "n_dims", "dims",
         "type_id", "offset"],
    )
    _write_csv(
        out / "interesting_metadata.csv",
        interesting,
        ["relative_path", "folder", "key", "type", "array_length",
         "key_hit", "value_hit", "value_excerpt"],
    )
    _write_csv(
        out / "interesting_strings.csv",
        strings,
        ["relative_path", "folder", "byte_offset_approx", "hits", "string"],
    )

    folders: Dict[str, Dict[str, Any]] = {}
    for r in manifest:
        top = r["relative_path"].replace("\\", "/").split("/")[0]
        x = folders.setdefault(
            top,
            {"folder": top, "file_count": 0, "total_size_bytes": 0,
             "gguf_count": 0, "gguf_sha256s": []},
        )
        x["file_count"] += 1
        x["total_size_bytes"] += int(r["size_bytes"])
        if r["suffix"] == ".gguf":
            x["gguf_count"] += 1
            x["gguf_sha256s"].append(r["sha256"])
    folder_rows: List[Dict[str, Any]] = []
    for v in sorted(folders.values(), key=lambda x: x["folder"]):
        v["gguf_sha256s"] = "|".join(v["gguf_sha256s"])
        folder_rows.append(v)
    _write_csv(
        out / "folder_comparison.csv",
        folder_rows,
        ["folder", "file_count", "total_size_bytes", "gguf_count", "gguf_sha256s"],
    )

    with (out / "gguf_metadata_full.json").open("w", encoding="utf-8") as f:
        json.dump(full, f, indent=2, ensure_ascii=False)

    summary = {
        "tool": "gguf-inspect",
        "version": "0.1.0",
        "root": str(root),
        "out": str(out),
        "started_epoch": start,
        "ended_epoch": time.time(),
        "file_count": len(files),
        "gguf_count": len(ggufs),
        "scan_strings": bool(scan_strings_flag),
        "notes": [
            "Static binary audit only",
            "No model loading",
            "No chat_template rendering",
            "No external API calls",
        ],
    }
    with (out / "run_summary.json").open("w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)
    return summary
