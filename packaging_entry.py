"""PyInstaller entry point — imports absolutely, then delegates to package CLI."""
import sys
from gguf_inspect.cli import main
sys.exit(main())
