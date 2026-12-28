#!/usr/bin/env python3
"""Merge missing transitive shared library dependencies into libffmpeg.zip.so.

youtubedl-android splits Termux usr/lib libraries between ffmpeg-0.18.1.aar
(libffmpeg.zip.so) and library-0.18.1.aar (libpython.zip.so). Without merging
the shared deps, libffmpeg.so fails on Android with:
  CANNOT LINK EXECUTABLE: library "libexpat.so.1" not found
  (plus libandroid-support.so, libandroid-posix-semaphore.so, libcrypto.so.3).

This script extracts both archives (preserving Unix symlinks), computes the full
recursive DT_NEEDED closure of libffmpeg.so / libffprobe.so / libqjs.so, copies
every missing library + symlink chain from libpython.zip.so into libffmpeg.zip.so,
repacks with Unix symlink metadata preserved, and fails if any dependency remains missing.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from collections import deque

# Standard public Android NDK / Bionic system libraries present on every API 24+ device
ANDROID_SYS_LIBS = {
    "libc.so",
    "libm.so",
    "libdl.so",
    "liblog.so",
    "libandroid.so",
    "libEGL.so",
    "libGLESv1_CM.so",
    "libGLESv2.so",
    "libGLESv3.so",
    "libOpenSLES.so",
    "libmediandk.so",
    "libvulkan.so",
    "libz.so",
    "libjnigraphics.so",
    "libnativewindow.so",
    "libaaudio.so",
    "libcamera2ndk.so",
    "libstdc++.so",
    "libbinder_ndk.so",
    "libneuralnetworks.so",
    "libsync.so",
    "libOpenMAXAL.so",
    "libicu.so",
}

# Libraries injected separately from the Android NDK during APK packaging
CI_NDK_LIBS = {"libc++_shared.so"}


def _get_needed(path: str) -> list[str]:
    out = subprocess.check_output(
        ["readelf", "-d", path], text=True, stderr=subprocess.DEVNULL
    )
    return re.findall(r"\(NEEDED\)\s+Shared library:\s+\[([^\]]+)\]", out)


def _extract_preserving_symlinks(zip_path: str, dest_dir: str) -> None:
    os.makedirs(dest_dir, exist_ok=True)
    real_dest = os.path.realpath(dest_dir)
    symlinks: list[tuple[str, str]] = []
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            name = info.filename
            if not name or name.startswith("/") or ".." in name.replace("\\", "/").split("/"):
                continue
            target = os.path.normpath(os.path.join(real_dest, name))
            if not (target == real_dest or target.startswith(real_dest + os.sep)):
                continue
            if info.is_dir():
                os.makedirs(target, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                symlinks.append((target, zf.read(info).decode("utf-8", errors="ignore").strip()))
                continue
            if os.path.lexists(target):
                os.unlink(target)
            with zf.open(info, "r") as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst, length=64 * 1024)
            if mode:
                os.chmod(target, mode & 0o777)
        for link_path, link_target in symlinks:
            if not link_target or link_target.startswith("/"):
                continue
            if os.path.lexists(link_path):
                os.unlink(link_path)
            os.symlink(link_target, link_path)


def _pack_preserving_symlinks(src_dir: str, out_zip: str) -> None:
    tmp_zip = out_zip + ".tmp"
    with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for root, dirs, files in os.walk(src_dir, followlinks=False):
            dirs.sort()
            files.sort()
            for name in dirs:
                full = os.path.join(root, name)
                rel = os.path.relpath(full, src_dir).replace(os.sep, "/") + "/"
                if os.path.islink(full):
                    info = zipfile.ZipInfo(rel.rstrip("/"))
                    info.create_system = 3
                    info.external_attr = (stat.S_IFLNK | 0o777) << 16
                    zf.writestr(info, os.readlink(full))
                else:
                    info = zipfile.ZipInfo(rel)
                    info.create_system = 3
                    info.external_attr = (stat.S_IFDIR | 0o755) << 16
                    zf.writestr(info, b"")
            for name in files:
                full = os.path.join(root, name)
                rel = os.path.relpath(full, src_dir).replace(os.sep, "/")
                if os.path.islink(full):
                    info = zipfile.ZipInfo(rel)
                    info.create_system = 3
                    info.external_attr = (stat.S_IFLNK | 0o777) << 16
                    zf.writestr(info, os.readlink(full))
                else:
                    st = os.lstat(full)
                    info = zipfile.ZipInfo(rel)
                    info.create_system = 3
                    mode = stat.S_IMODE(st.st_mode) or 0o644
                    info.external_attr = (stat.S_IFREG | mode) << 16
                    info.compress_type = zipfile.ZIP_DEFLATED
                    with open(full, "rb") as f:
                        zf.writestr(info, f.read())
    os.replace(tmp_zip, out_zip)


def _find(roots: list[str], name: str) -> str | None:
    for r in roots:
        p = os.path.join(r, name)
        if os.path.lexists(p):
            return p
    return None


def _copy_with_symlinks(src_dir: str, dst_dir: str, name: str, copied: list[str]) -> None:
    cur_name = name
    while True:
        src = os.path.join(src_dir, cur_name)
        dst = os.path.join(dst_dir, cur_name)
        if not os.path.lexists(src):
            break
        if os.path.lexists(dst):
            if os.path.islink(src):
                cur_name = os.readlink(src)
                continue
            break
        if os.path.islink(src):
            target = os.readlink(src)
            os.symlink(target, dst)
            copied.append(f"{cur_name} -> {target}")
            cur_name = target
        else:
            shutil.copy2(src, dst)
            copied.append(cur_name)
            break


def merge_and_verify(ffmpeg_zip: str, python_zip: str, libs_dir: str, out_zip: str) -> None:
    with tempfile.TemporaryDirectory(prefix="ffmerge_") as tmp:
        ff_dir = os.path.join(tmp, "ff")
        py_dir = os.path.join(tmp, "py")
        _extract_preserving_symlinks(ffmpeg_zip, ff_dir)
        _extract_preserving_symlinks(python_zip, py_dir)

        ff_usr = os.path.join(ff_dir, "usr", "lib")
        py_usr = os.path.join(py_dir, "usr", "lib")

        roots_to_check = [b for b in ("libffmpeg.so", "libffprobe.so", "libqjs.so") if os.path.isfile(os.path.join(libs_dir, b))]
        if not roots_to_check:
            raise SystemExit(f"ERROR: No target binaries found in {libs_dir}")

        q: deque[str] = deque(roots_to_check)
        seen: set[str] = set()
        copied: list[str] = []
        missing: dict[str, list[str]] = {}

        while q:
            name = q.popleft()
            if name in seen:
                continue
            seen.add(name)

            path = _find([ff_usr, libs_dir], name)
            if path is None:
                if _find([py_usr], name) is not None:
                    _copy_with_symlinks(py_usr, ff_usr, name, copied)
                    path = _find([ff_usr, libs_dir], name)

            if path is None:
                if name not in CI_NDK_LIBS:
                    missing.setdefault(name, []).append("unresolved")
                continue

            for dep in _get_needed(path):
                if dep in ANDROID_SYS_LIBS or dep in CI_NDK_LIBS:
                    continue
                if dep not in seen:
                    q.append(dep)

        if missing:
            raise SystemExit(f"ERROR: Missing transitive ELF deps after merge: {sorted(missing.keys())}")

        print(f"Copied {len(copied)} missing entries from libpython.zip.so: {copied}")
        _pack_preserving_symlinks(ff_dir, out_zip)

        # Round-trip verification on repacked archive
        verify_dir = os.path.join(tmp, "verify")
        _extract_preserving_symlinks(out_zip, verify_dir)
        v_usr = os.path.join(verify_dir, "usr", "lib")
        q2: deque[str] = deque(roots_to_check)
        seen2: set[str] = set()
        still_missing: list[str] = []
        while q2:
            name = q2.popleft()
            if name in seen2:
                continue
            seen2.add(name)
            p = _find([v_usr, libs_dir], name)
            if p is None:
                if name not in CI_NDK_LIBS:
                    still_missing.append(name)
                continue
            for dep in _get_needed(p):
                if dep not in ANDROID_SYS_LIBS and dep not in CI_NDK_LIBS and dep not in seen2:
                    q2.append(dep)

        if still_missing:
            raise SystemExit(f"ERROR: Round-trip verify found missing libs: {sorted(still_missing)}")
        print(f"SUCCESS: Verified {len(seen2)} libs in full closure of {roots_to_check}; 0 missing!")
        print(f"Repacked archive: {out_zip} ({os.path.getsize(out_zip):,} bytes)")


def main() -> None:
    if len(sys.argv) != 5:
        print(f"Usage: {sys.argv[0]} <ffmpeg_zip> <python_zip> <libs_dir> <out_zip>", file=sys.stderr)
        raise SystemExit(2)
    merge_and_verify(sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4])


if __name__ == "__main__":
    main()
