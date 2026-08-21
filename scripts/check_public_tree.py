"""Fail CI when common credentials or account-specific identifiers are committed."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PATTERNS = {
    "Google API key": re.compile(r"AIza[0-9A-Za-z_-]{30,}"),
    "AWS access key": re.compile(r"(?:AKIA|ASIA)[0-9A-Z]{16}"),
    "private key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    "non-placeholder AWS account ID": re.compile(r"(?<!\d)(?!0{12}|1{12})\d{12}(?!\d)"),
    "non-example email": re.compile(r"[A-Za-z0-9._%+-]+@(?!example\.com\b)[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
}


def public_files() -> list[Path]:
    """Return committed plus untracked, non-ignored files (the future public tree)."""

    output = subprocess.check_output(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"], cwd=ROOT
    )
    return [ROOT / item.decode() for item in output.split(b"\0") if item]


def main() -> None:
    findings: list[str] = []
    for path in public_files():
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        relative = path.relative_to(ROOT)
        for name, pattern in PATTERNS.items():
            # Integrity lockfiles can contain maintainer metadata and arbitrary numeric
            # hash fragments. Credential patterns remain checked in every file.
            if path.name in {"package-lock.json", "uv.lock"} and name in {
                "non-placeholder AWS account ID",
                "non-example email",
            }:
                continue
            if pattern.search(text):
                findings.append(f"{relative}: possible {name}")
    if findings:
        raise SystemExit("Public-tree safety check failed:\n" + "\n".join(findings))
    print("Public-tree safety check passed.")


if __name__ == "__main__":
    main()
