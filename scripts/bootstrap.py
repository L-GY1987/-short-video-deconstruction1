#!/usr/bin/env python3
"""Install runtime dependencies and pre-cache the Whisper model.

Run once per machine (or after upgrading Python). Safe to re-run.
"""

import os
import subprocess
import sys


def run(command):
    print("+", " ".join(command), flush=True)
    subprocess.check_call(command)


def main():
    run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "imageio-ffmpeg",
            "faster-whisper==1.2.1",
        ]
    )

    env = os.environ.copy()
    env.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    os.environ["HF_ENDPOINT"] = env["HF_ENDPOINT"]
    from huggingface_hub import snapshot_download

    path = snapshot_download(
        "Systran/faster-whisper-small",
        allow_patterns=["*.bin", "*.json", "*.txt", "*.model"],
    )
    print("MODEL_PATH:", path)


if __name__ == "__main__":
    main()
