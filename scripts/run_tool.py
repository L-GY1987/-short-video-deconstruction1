#!/usr/bin/env python3
"""Cross-platform launcher for the short-video deconstruction engine.

All engine commands must be invoked through this launcher, which:
  * locates ffmpeg dynamically (PATH first, then imageio-ffmpeg),
  * writes ffmpeg/ffprobe wrappers into a private runtime bin directory,
  * injects the compatibility layer via PYTHONPATH,
  * points Hugging Face downloads at the accessible mirror.

Usage:
    python run_tool.py <engine command> [args ...]

Examples:
    python run_tool.py environment
    python run_tool.py preflight "/abs/path/video.mp4"
    python run_tool.py prepare "/abs/path/video.mp4"
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
SCRIPTS = SKILL_DIR / "scripts"
ENGINE = SCRIPTS / "analyze_video.py"
COMPAT = SCRIPTS / "_compat"
RUNTIME = SCRIPTS / "_runtime"
BIN = RUNTIME / "bin"
FFPROBE_SHIM = SCRIPTS / "ffprobe_shim.py"


def _find_ffmpeg():
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def _write_wrappers(ffmpeg):
    BIN.mkdir(parents=True, exist_ok=True)
    python_exe = sys.executable
    if os.name == "nt":
        (BIN / "ffmpeg.bat").write_text(
            f'@echo off\n"{ffmpeg}" %*\n', encoding="utf-8"
        )
        (BIN / "ffprobe.bat").write_text(
            f'@echo off\n"{python_exe}" "{FFPROBE_SHIM}" %*\n', encoding="utf-8"
        )
    else:
        for name, body in (
            ("ffmpeg", f'#!/bin/sh\nexec "{ffmpeg}" "$@"\n'),
            (
                "ffprobe",
                f'#!/bin/sh\nexec "{python_exe}" "{FFPROBE_SHIM}" "$@"\n',
            ),
        ):
            target = BIN / name
            target.write_text(body, encoding="utf-8")
            target.chmod(0o755)


def main():
    if not ENGINE.exists():
        print(f"Engine not found: {ENGINE}", file=sys.stderr)
        return 2
    ffmpeg = _find_ffmpeg()
    if not ffmpeg:
        print(
            "缺少 ffmpeg。请先运行: python scripts/bootstrap.py",
            file=sys.stderr,
        )
        return 2
    _write_wrappers(ffmpeg)

    env = os.environ.copy()
    env["PATH"] = str(BIN) + os.pathsep + env.get("PATH", "")
    env["PYTHONPATH"] = str(COMPAT) + os.pathsep + env.get("PYTHONPATH", "")
    env["HF_ENDPOINT"] = "https://hf-mirror.com"
    env["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
    return subprocess.run(
        [sys.executable, str(ENGINE)] + sys.argv[1:], env=env
    ).returncode


if __name__ == "__main__":
    sys.exit(main())
