"""Build reproducible Linux ZIP artifacts for AgentCore Runtime and Lambda."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app" / "VideoDigestAgent"
SCOUT = ROOT / "functions" / "scout"
DEFAULT_OUTPUT = ROOT / ".artifacts"
ZIP_TIMESTAMP = (2020, 1, 1, 0, 0, 0)


def run(command: list[str]) -> None:
    subprocess.run(command, cwd=ROOT, check=True)


def add_tree(archive: zipfile.ZipFile, root: Path) -> None:
    for path in sorted(root.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts or path.suffix in {".pyc", ".pyo"}:
            continue
        relative = path.relative_to(root).as_posix()
        info = zipfile.ZipInfo(relative, ZIP_TIMESTAMP)
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = 0o644 << 16
        archive.writestr(info, path.read_bytes())


def build_agent(output: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="agent-runtime-lab-") as temp_directory:
        temp = Path(temp_directory)
        requirements = temp / "requirements.txt"
        stage = temp / "stage"
        stage.mkdir()
        run(
            [
                "uv",
                "--quiet",
                "export",
                "--project",
                str(APP),
                "--frozen",
                "--no-dev",
                "--no-emit-project",
                "--format",
                "requirements-txt",
                "--output-file",
                str(requirements),
            ]
        )
        run(
            [
                "uv",
                "--quiet",
                "pip",
                "install",
                "--requirement",
                str(requirements),
                "--target",
                str(stage),
                "--python-version",
                "3.12",
                "--python-platform",
                "aarch64-manylinux_2_28",
                "--only-binary",
                ":all:",
            ]
        )
        shutil.copy2(APP / "main.py", stage / "main.py")
        shutil.copytree(APP / "video_digest", stage / "video_digest")
        with zipfile.ZipFile(output, "w") as archive:
            add_tree(archive, stage)


def build_scout(output: Path) -> None:
    with zipfile.ZipFile(output, "w") as archive:
        add_tree(archive, SCOUT)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-directory", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    output_directory = args.output_directory.resolve()
    output_directory.mkdir(parents=True, exist_ok=True)

    agent_zip = output_directory / "agent-runtime.zip"
    scout_zip = output_directory / "scout.zip"
    build_agent(agent_zip)
    build_scout(scout_zip)
    print(f"Built {agent_zip.relative_to(ROOT)} and {scout_zip.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
