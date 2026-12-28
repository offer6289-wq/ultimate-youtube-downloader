"""Entry point for Ultimate YouTube Downloader (Desktop + Android)."""

from __future__ import annotations

import os
import sys

# Ensure project root is on sys.path for both desktop and Buildozer/p4a launches
ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

# Configure Kivy before importing Window / App widgets
os.environ.setdefault("KIVY_NO_ARGS", "1")


def _configure_certifi() -> None:
    """Ensure SSL certificate verification works cleanly inside Android APKs."""
    try:
        import certifi

        ca_path = certifi.where()
        if ca_path and os.path.isfile(ca_path):
            os.environ.setdefault("SSL_CERT_FILE", ca_path)
            os.environ.setdefault("REQUESTS_CA_BUNDLE", ca_path)
    except Exception:
        pass


def main() -> None:
    # Android/Kivy may leave sys.stdout/sys.stderr non-file-like; yt-dlp
    # writes errors to them and crashes ("'str' object has no attribute
    # 'write'") on e.g. members-only videos. Fix streams before anything.
    try:
        from core.utils import ensure_std_streams

        ensure_std_streams()
    except Exception:
        pass
    _configure_certifi()
    from ui.app import UltimateDownloaderApp

    UltimateDownloaderApp().run()


if __name__ == "__main__":
    main()
