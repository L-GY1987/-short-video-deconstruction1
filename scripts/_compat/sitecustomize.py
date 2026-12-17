"""Compatibility patches injected via PYTHONPATH by run_tool.py.

Loaded automatically by the Python interpreter in every child process.

1. Windows: analyze_video.py imports `fcntl` at module level. Inject a no-op
   stub because the module does not exist on Windows. The engine only uses it
   for a local, no-contention lock.
2. PyAV >= 15: faster-whisper 1.2.1 passes the removed `metadata_errors`
   keyword to av.open(). Strip it so transcription works with current PyAV
   releases. This replaces the earlier approach of editing site-packages.
"""

import sys

# --- fcntl stub for Windows ---
try:
    import fcntl  # noqa: F401
except ImportError:
    import types

    _fcntl = types.ModuleType("fcntl")
    _fcntl.LOCK_EX = 2
    _fcntl.LOCK_UN = 8

    def _noop(*_args, **_kwargs):
        return None

    _fcntl.flock = _noop
    _fcntl.lockf = _noop
    sys.modules["fcntl"] = _fcntl

# --- PyAV compatibility for faster-whisper ---
try:
    import av

    if not getattr(av, "_wb_compat_open", False):
        _original_open = av.open

        def _open(*args, **kwargs):
            kwargs.pop("metadata_errors", None)
            return _original_open(*args, **kwargs)

        av.open = _open
        av._wb_compat_open = True
except Exception:
    pass
