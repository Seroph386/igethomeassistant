"""Public-repository hygiene check for Stage 4M.

The check is intentionally generic: it rejects sensitive file categories and
household-looking network details without embedding any real inventory values.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]

FORBIDDEN_NAME_PARTS = (
    ".storage",
    ".cloud",
    "secrets.yaml",
    "home-assistant_v2.db",
    "backups",
    "traces",
    "raw-traces",
    "conversation-traces",
    "home-assistant.log",
)
FORBIDDEN_SUFFIXES = (".db", ".log", ".tar", ".gz", ".zip", ".trace")
PRIVATE_ADDRESS_RE = re.compile(
    r"https?://(?:localhost|127\.|192\.168\.|10\.|172\.(?:1[6-9]|2\d|3[01])\.|\S+\.local\b)",
    re.IGNORECASE,
)
OLLAMA_DEFAULT_PORT_RE = re.compile(r":" + "11434" + r"\b")


def _relative(path: Path) -> str:
    return path.relative_to(REPO_ROOT).as_posix()


def main() -> int:
    errors: list[str] = []
    checked = 0

    for path in sorted(REPO_ROOT.rglob("*")):
        if ".git" in path.parts or "__pycache__" in path.parts:
            continue
        if not path.is_file() or path.suffix.lower() == ".pyc":
            continue
        relative = _relative(path)
        lowered = relative.lower()

        if any(part in lowered for part in FORBIDDEN_NAME_PARTS):
            errors.append(f"forbidden path: {relative}")
        if lowered.endswith(FORBIDDEN_SUFFIXES):
            errors.append(f"forbidden file suffix: {relative}")

        if path.suffix.lower() in (".py", ".md", ".json", ".yml", ".yaml"):
            text = path.read_text(encoding="utf-8")
            if PRIVATE_ADDRESS_RE.search(text):
                errors.append(f"private network address in {relative}")
            if OLLAMA_DEFAULT_PORT_RE.search(text):
                errors.append(f"default Ollama endpoint in {relative}")
            if path.suffix.lower() == ".json" and "fixtures" in path.parts:
                try:
                    payload = json.loads(text)
                except json.JSONDecodeError as exc:
                    errors.append(f"invalid fixture JSON {relative}: {exc}")
                else:
                    if payload.get("synthetic") is not True:
                        errors.append(f"fixture not marked synthetic: {relative}")
        checked += 1

    license_text = (REPO_ROOT / "LICENSE").read_text(encoding="utf-8")
    if "GNU GENERAL PUBLIC LICENSE" not in license_text:
        errors.append("LICENSE no longer appears to be GPL")

    if errors:
        for error in errors:
            print(f"ERROR {error}")
        return 1

    print(f"hygiene ok: {checked} files checked")
    return 0


if __name__ == "__main__":
    sys.exit(main())
