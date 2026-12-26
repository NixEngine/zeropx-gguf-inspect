"""gguf-inspect — zero-dependency static inspection of GGUF model files.

Read-only. No model loading. No `chat_template` rendering. No Jinja
evaluation. No network. Suitable for pre-flight inspection of an unknown
GGUF before you put it in front of llama.cpp / Ollama / LM Studio.
"""

__version__ = "0.3.0"

from .core import (
    GGUFParseError,
    parse_gguf,
    scan_strings,
    audit_root,
    sha256_file,
    KEY_PATTERNS_DEFAULT,
    STRING_PATTERNS_DEFAULT,
)
from .report import render_report, write_report

__all__ = [
    "GGUFParseError",
    "parse_gguf",
    "scan_strings",
    "audit_root",
    "sha256_file",
    "KEY_PATTERNS_DEFAULT",
    "STRING_PATTERNS_DEFAULT",
    "render_report",
    "write_report",
    "__version__",
]
