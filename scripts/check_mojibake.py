#!/usr/bin/env python3
"""Fail when tracked text files contain precise mojibake sequences.

The check scans tracked files only and skips binary/generated file extensions.
Single characters that are valid in Traditional Chinese, Vietnamese, French, or
other supported locales are deliberately not treated as corruption evidence.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

SKIP_PATHS = {
    "backend_api_python/tests/test_market_symbol_seed_integrity.py",
}

SKIP_SUFFIXES = {
    ".gif",
    ".ico",
    ".jpeg",
    ".jpg",
    ".lock",
    ".pdf",
    ".png",
    ".pyc",
    ".svg",
    ".webp",
    ".zip",
}


def _characters(*code_points: int) -> str:
    return "".join(chr(code_point) for code_point in code_points)


MOJIBAKE_MARKERS = {
    _characters(0x040E, 0x0404): "UTF-8 punctuation decoded through the wrong legacy code page",
    _characters(0x0432, 0x2013): "UTF-8 symbol decoded through the wrong legacy code page",
    _characters(0x951F, 0x65A4, 0x62F7): "UTF-8 decoded repeatedly through GBK/CP936",
    _characters(0xFFFD): "Unicode replacement character",
    _characters(0x00EF, 0x00BF, 0x00BD): "UTF-8 replacement character decoded as Latin-1",
    _characters(0x00E2, 0x20AC, 0x201C): "UTF-8 left double quote decoded as Windows-1252",
    _characters(0x00E2, 0x20AC, 0x201D): "UTF-8 em dash decoded as Windows-1252",
    _characters(0x00E2, 0x20AC, 0x2013): "UTF-8 en dash decoded as Windows-1252",
    _characters(0x00C2, 0x00A0): "UTF-8 non-breaking space decoded as Latin-1",
    _characters(0x00C2, 0x00B7): "UTF-8 middle dot decoded as Latin-1",
    _characters(0x00C3, 0x00A9): "UTF-8 accented character decoded as Latin-1",
    _characters(0x00C3, 0x00A8): "UTF-8 accented character decoded as Latin-1",
    _characters(0x00C3, 0x00AA): "UTF-8 accented character decoded as Latin-1",
    _characters(0x00C3, 0x00B4): "UTF-8 accented character decoded as Latin-1",
    _characters(0x00C3, 0x00BC): "UTF-8 accented character decoded as Latin-1",
}


def has_private_use_char(text: str) -> bool:
    """Private-use code points often appear after failed UTF-8/GBK recovery."""
    return any(chr(0xE000) <= char <= chr(0xF8FF) for char in text)


def tracked_files() -> list[Path]:
    completed = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
    )
    paths = completed.stdout.decode("utf-8", errors="replace").split("\0")
    return [REPO_ROOT / p for p in paths if p]


def should_scan(path: Path) -> bool:
    if path.relative_to(REPO_ROOT).as_posix() in SKIP_PATHS:
        return False
    if path.suffix.lower() in SKIP_SUFFIXES:
        return False
    parts = set(path.relative_to(REPO_ROOT).parts)
    return not ({"node_modules", "dist", "__pycache__"} & parts)


def main() -> int:
    hits: list[str] = []
    for path in tracked_files():
        if not should_scan(path) or not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        rel = path.relative_to(REPO_ROOT).as_posix()
        for line_no, line in enumerate(text.splitlines(), start=1):
            if has_private_use_char(line):
                preview = line.strip()
                if len(preview) > 160:
                    preview = preview[:157] + "..."
                hits.append(f"{rel}:{line_no}: private-use mojibake marker: {preview}")
                continue
            for marker, reason in MOJIBAKE_MARKERS.items():
                if marker in line:
                    preview = line.strip()
                    if len(preview) > 160:
                        preview = preview[:157] + "..."
                    hits.append(f"{rel}:{line_no}: {reason}: {preview}")
                    break

    if hits:
        print("Mojibake check FAILED. Suspect encoding corruption found:", file=sys.stderr)
        for hit in hits:
            print(f"  {hit}", file=sys.stderr)
        print(
            "\nLikely cause: UTF-8 text was read with a legacy encoding such as GBK/CP936 "
            "or Windows-1252 and then saved back as UTF-8.",
            file=sys.stderr,
        )
        return 1

    print("Mojibake check OK. No tracked text files contain known corruption markers.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
