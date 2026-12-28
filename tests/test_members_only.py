"""Regression tests: members-only videos, broken std streams, cookies import.

Bug: on Android/Kivy, sys.stderr may not be file-like. yt-dlp then crashed
with "'str' object has no attribute 'write'" while reporting the
members-only error, masking the real problem. Normal videos never print,
so they worked.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.cookies import CookiesImportError, import_cookies_bytes, validate_cookies_text
from core.errors import VideoUnavailableError, classify_error
from core.extractor import YtdlpLogger, build_common_ydl_opts
from core.utils import ensure_std_streams

MEMBERS_ERROR = "ERROR: Join this channel to get access to members-only content like this video"


def test_members_only_error_classification_guides_to_cookies_import():
    err = classify_error(Exception(MEMBERS_ERROR))
    assert isinstance(err, VideoUnavailableError)
    assert "members-only" in err.user_message
    assert "Import Cookies File" in err.user_message
    assert "cookies.txt" in err.user_message


def test_ensure_std_streams_repairs_string_streams(monkeypatch):
    monkeypatch.setattr(sys, "stdout", "logcat")
    monkeypatch.setattr(sys, "stderr", "logcat")
    ensure_std_streams()
    assert callable(sys.stdout.write)
    assert callable(sys.stderr.write)
    sys.stderr.write("ok\n")  # must not raise AttributeError


def test_ydl_opts_include_logger_and_survive_broken_stderr(monkeypatch):
    monkeypatch.setattr(sys, "stdout", "logcat")
    monkeypatch.setattr(sys, "stderr", "logcat")
    opts = build_common_ydl_opts()
    assert isinstance(opts["logger"], YtdlpLogger)
    # Simulate yt-dlp's members-only error reporting path.
    opts["logger"].warning("test warning")
    opts["logger"].error(MEMBERS_ERROR)
    assert any("members-only" in m for m in opts["logger"].messages)


def test_ytdlp_report_error_surfaces_real_error_not_attribute_error(monkeypatch):
    yt_dlp = __import__("yt_dlp")
    monkeypatch.setattr(sys, "stdout", "logcat")
    monkeypatch.setattr(sys, "stderr", "logcat")
    opts = build_common_ydl_opts()
    opts["skip_download"] = True
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.report_error("Join this channel to get access to members-only content")
    except AttributeError as exc:  # the original bug
        raise AssertionError(f"regression: {exc}") from exc
    except Exception as exc:
        assert "members-only" in str(exc)
    else:
        raise AssertionError("report_error should raise the real error")


VALID_COOKIES = (
    "# Netscape HTTP Cookie File\n"
    ".youtube.com\tTRUE\t/\tTRUE\t1893456000\tSID\tfake-value\n"
    "#HttpOnly_.google.com\tTRUE\t/\tTRUE\t1893456000\tHSID\tfake-value\n"
    "youtube.com\tFALSE\t/\tTRUE\t1893456000\tPREF\tfake-value\n"
    "#HttpOnly_youtube.com\tFALSE\t/\tTRUE\t1893456000\tLOGIN_INFO\tfake-value\n"
)


def test_validate_cookies_text_counts_youtube_cookies():
    assert validate_cookies_text(VALID_COOKIES) == 4


def test_validate_cookies_text_rejects_garbage_and_non_youtube():
    for bad in ("", "hello world", ".example.com\tTRUE\t/\tTRUE\t1893456000\tSID\tx\n"):
        try:
            validate_cookies_text(bad)
        except CookiesImportError:
            pass
        else:
            raise AssertionError(f"should reject: {bad!r}")


def test_import_cookies_bytes_saves_into_private_dir(tmp_path):
    dest = import_cookies_bytes(VALID_COOKIES.encode(), str(tmp_path))
    assert dest == os.path.join(str(tmp_path), "cookies.txt")
    with open(dest, encoding="utf-8") as fh:
        assert "youtube.com" in fh.read()
