"""Cookies.txt (Netscape format) validation and import helpers.

Members-only / private / age-restricted videos need cookies from an account
that is allowed to watch them. The user exports cookies.txt from their own
browser (logged in to their own account) and imports it into the app; the
file is copied into app-private storage so yt-dlp can read it by path.
No credentials are ever hardcoded or requested by the app itself.
"""

from __future__ import annotations

import os
import shutil

from .errors import DownloaderError

# Domains whose cookies prove this is a YouTube/Google session export.
_YOUTUBE_COOKIE_DOMAINS = ("youtube.com", "google.com", "youtu.be")


class CookiesImportError(DownloaderError):
    def __init__(self, user_message: str, detail: str = ""):
        super().__init__(user_message, detail, category="cookies")


def validate_cookies_text(text: str) -> int:
    """Return the number of YouTube/Google cookies in Netscape-format text.

    Raises CookiesImportError with a clear message when the file is not a
    usable Netscape cookies.txt export.
    """
    if not text or not text.strip():
        raise CookiesImportError(
            "The selected cookies file is empty. Export cookies.txt again "
            "from a browser logged in to your YouTube account."
        )
    count = 0
    saw_cookie_line = False
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("#") and not line.startswith("#HttpOnly_"):
            continue
        parts = line.split("\t")
        if len(parts) < 7:
            continue
        saw_cookie_line = True
        domain = parts[0].lower().removeprefix("#httponly_").lstrip(".")
        if any(domain == d or domain.endswith("." + d) for d in _YOUTUBE_COOKIE_DOMAINS):
            count += 1
    if not saw_cookie_line:
        raise CookiesImportError(
            "This does not look like a Netscape-format cookies.txt file. "
            "Use a browser extension such as 'Get cookies.txt LOCALLY' while "
            "logged in to your YouTube account, then import that file."
        )
    if count == 0:
        raise CookiesImportError(
            "No YouTube/Google cookies were found in this file. Export "
            "cookies.txt from youtube.com while logged in to the account "
            "that owns the channel or has its membership."
        )
    return count


def import_cookies_file(src_path: str, dest_dir: str) -> str:
    """Validate src_path and copy it to dest_dir/cookies.txt; return dest path."""
    if not src_path or not os.path.isfile(src_path):
        raise CookiesImportError(f"Cookies file not found: {src_path or '(empty path)'}")
    with open(src_path, "r", encoding="utf-8", errors="replace") as fh:
        validate_cookies_text(fh.read())
    os.makedirs(dest_dir, exist_ok=True)
    dest = os.path.join(dest_dir, "cookies.txt")
    if os.path.abspath(src_path) != os.path.abspath(dest):
        shutil.copyfile(src_path, dest)
    try:
        os.chmod(dest, 0o600)
    except OSError:
        pass
    return dest


def import_cookies_bytes(data: bytes, dest_dir: str) -> str:
    """Validate raw cookies.txt bytes (e.g. from Android SAF) and save them."""
    text = data.decode("utf-8", errors="replace")
    validate_cookies_text(text)
    os.makedirs(dest_dir, exist_ok=True)
    dest = os.path.join(dest_dir, "cookies.txt")
    with open(dest, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    try:
        os.chmod(dest, 0o600)
    except OSError:
        pass
    return dest
