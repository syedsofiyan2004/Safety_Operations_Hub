"""Create a local .env with freshly generated database passwords (never overwrites an existing file).

The LLM credential is NOT written here: Compose passes ANTHROPIC_API_KEY from the host environment
to the worker only.
"""
import secrets
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
env = root / ".env"
if env.exists():
    print(".env already exists; leaving it unchanged")
    sys.exit(0)
mode = sys.argv[1] if len(sys.argv) > 1 else "fixture"
if mode not in ("fixture", "external_dev"):
    sys.exit("usage: python scripts/init_env.py [fixture|external_dev]")
env.write_text(
    "# Local secrets - generated, git-ignored. Do not commit.\n"
    f"SOH_OWNER_DB_PASSWORD={secrets.token_hex(24)}\n"
    f"SOH_APP_DB_PASSWORD={secrets.token_hex(24)}\n"
    f"SOH_EXTRACTION_MODE={mode}\n"
    "SOH_LLM_MODEL=\n",
    encoding="utf-8",
)
print(f"wrote {env.name} (extraction mode: {mode})")
