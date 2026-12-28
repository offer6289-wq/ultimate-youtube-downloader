"""Unit tests for URL validation, error classification, format/language extraction, and container matching."""

from __future__ import annotations

import os
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.dependency_manager import check_dependencies
from core.errors import (
    InsufficientStorageError,
    InvalidURLError,
    MissingDependencyError,
    NetworkError,
    StoragePermissionError,
    UnsupportedFormatError,
    VideoUnavailableError,
    classify_error,
)
from core.extractor import choose_output_container, parse_info_dict
from core.storage import ensure_storage_ready, finalize_to_downloads
from core.url_validator import extract_video_id, validate_youtube_url
from core.utils import format_bytes, format_duration, format_eta, format_speed, sanitize_filename


class TestURLValidator:
    @pytest.mark.parametrize(
        "url,expected_id",
        [
            ("https://www.youtube.com/watch?v=jNQXAC9IVRw", "jNQXAC9IVRw"),
            ("https://youtu.be/dQw4w9WgXcQ?t=42", "dQw4w9WgXcQ"),
            ("https://m.youtube.com/watch?v=aqz-KE-bpKQ&list=PL123", "aqz-KE-bpKQ"),
            ("https://www.youtube.com/shorts/abcdefghijk", "abcdefghijk"),
            ("https://music.youtube.com/watch?v=1234567890_", "1234567890_"),
            ("https://www.youtube.com/embed/jNQXAC9IVRw", "jNQXAC9IVRw"),
            ("youtu.be/jNQXAC9IVRw", "jNQXAC9IVRw"),
        ],
    )
    def test_valid_urls(self, url, expected_id):
        res = validate_youtube_url(url)
        assert res.video_id == expected_id
        assert res.normalized_url == f"https://www.youtube.com/watch?v={expected_id}"

    @pytest.mark.parametrize(
        "bad_url",
        [
            "",
            "   ",
            "not a url",
            "https://vimeo.com/123456789",
            "https://www.youtube.com/playlist?list=PL1234567",
            "https://www.youtube.com/watch?v=short",
        ],
    )
    def test_invalid_urls(self, bad_url):
        with pytest.raises(InvalidURLError):
            validate_youtube_url(bad_url)

    def test_extract_video_id_none(self):
        assert extract_video_id("https://example.com/watch?v=jNQXAC9IVRw") is None


class TestDynamicExtractorAndContainers:
    def _sample_info(self):
        return {
            "id": "testVid1234",
            "title": "Sample Multi-Language Video",
            "channel": "Demo Channel",
            "channel_id": "UC123",
            "duration": 120,
            "thumbnail": "https://i.ytimg.com/vi/testVid1234/hqdefault.jpg",
            "view_count": 150000,
            "formats": [
                {
                    "format_id": "137",
                    "ext": "mp4",
                    "width": 1920,
                    "height": 1080,
                    "fps": 30,
                    "vcodec": "avc1.640028",
                    "acodec": "none",
                    "filesize": 20_000_000,
                    "format_note": "1080p",
                },
                {
                    "format_id": "313",
                    "ext": "webm",
                    "width": 3840,
                    "height": 2160,
                    "fps": 60,
                    "vcodec": "vp09.00.51.08",
                    "acodec": "none",
                    "filesize": 95_000_000,
                    "format_note": "2160p60",
                },
                {
                    "format_id": "18",
                    "ext": "mp4",
                    "width": 640,
                    "height": 360,
                    "fps": 30,
                    "vcodec": "avc1.42001E",
                    "acodec": "mp4a.40.2",
                    "filesize": 5_000_000,
                },
                {
                    "format_id": "140-en",
                    "ext": "m4a",
                    "vcodec": "none",
                    "acodec": "mp4a.40.2",
                    "abr": 128,
                    "language": "en",
                    "format_note": "English original",
                    "language_preference": 10,
                    "filesize": 2_000_000,
                },
                {
                    "format_id": "251-hi",
                    "ext": "webm",
                    "vcodec": "none",
                    "acodec": "opus",
                    "abr": 135,
                    "language": "hi",
                    "format_note": "Hindi dubbed",
                    "filesize": 2_100_000,
                },
                {
                    "format_id": "251-ja",
                    "ext": "webm",
                    "vcodec": "none",
                    "acodec": "opus",
                    "abr": 130,
                    "language": "ja",
                    "format_note": "Japanese",
                    "filesize": 2_050_000,
                },
                {
                    "format_id": "251-zz",
                    "ext": "webm",
                    "vcodec": "none",
                    "acodec": "opus",
                    "abr": 128,
                    "language": "zz-Latn",
                    "format_note": "Custom Dynamic Lang",
                    "filesize": 1_900_000,
                },
                {
                    "format_id": "sb0",
                    "ext": "mhtml",
                    "vcodec": "none",
                    "acodec": "none",
                    "format_note": "storyboard",
                },
            ],
        }

    def test_parses_all_resolutions_and_dynamic_languages(self):
        info = parse_info_dict("https://www.youtube.com/watch?v=testVid1234", self._sample_info())
        assert [v.height for v in info.video_formats] == [2160, 1080, 360]
        assert info.video_formats[0].resolution_label == "2160p 4K"
        assert info.video_formats[0].is_video_only is True
        assert info.video_formats[2].is_video_only is False

        lang_codes = [code for code, _name in info.available_languages]
        assert "en" in lang_codes
        assert "hi" in lang_codes
        assert "ja" in lang_codes
        assert "zz-Latn" in lang_codes  # Non-hardcoded dynamic language preserved!

    def test_container_compatibility_decisions(self):
        info = parse_info_dict("https://www.youtube.com/watch?v=testVid1234", self._sample_info())
        v1080_h264 = [v for v in info.video_formats if v.format_id == "137"][0]
        v4k_vp9 = [v for v in info.video_formats if v.format_id == "313"][0]
        a_aac = [a for a in info.audio_formats if a.format_id == "140-en"][0]
        a_opus = [a for a in info.audio_formats if a.format_id == "251-hi"][0]

        # H.264 + AAC -> MP4 lossless copy
        d1 = choose_output_container(v1080_h264, a_aac)
        assert d1.container == "mp4" and d1.video_stream_copy and d1.audio_stream_copy

        # VP9 + Opus -> WebM lossless copy
        d2 = choose_output_container(v4k_vp9, a_opus)
        assert d2.container == "webm" and d2.video_stream_copy and d2.audio_stream_copy

        # H.264 + Opus (default prefer_mp4=False) -> MKV lossless copy
        d3 = choose_output_container(v1080_h264, a_opus, prefer_mp4=False)
        assert d3.container == "mkv" and d3.video_stream_copy and d3.audio_stream_copy

        # H.264 + Opus (prefer_mp4=True) -> MP4 with AAC audio re-encode
        d4 = choose_output_container(v1080_h264, a_opus, prefer_mp4=True)
        assert d4.container == "mp4" and d4.video_stream_copy and not d4.audio_stream_copy
        assert d4.audio_reencode_codec == "aac"


class TestErrorClassifier:
    def test_classifies_common_errors(self):
        assert isinstance(classify_error(Exception("ERROR: Private video. Sign in")), VideoUnavailableError)
        assert isinstance(classify_error(Exception("ERROR: Video unavailable")), VideoUnavailableError)
        assert isinstance(classify_error(Exception("ERROR: Requested format is not available")), UnsupportedFormatError)
        assert isinstance(classify_error(Exception("HTTP Error 429: Too Many Requests")), NetworkError)
        assert isinstance(classify_error(Exception("No module named 'yt_dlp'")), MissingDependencyError)
        assert isinstance(classify_error(PermissionError("Permission denied")), StoragePermissionError)
        assert isinstance(classify_error(OSError(28, "No space left on device")), InsufficientStorageError)


class TestStorageAndUtils:
    def test_formatting_and_sanitize(self):
        assert format_bytes(1536) == "1.5 KB"
        assert format_duration(3661) == "1:01:01"
        assert format_speed(2 * 1024 * 1024) == "2.0 MB/s"
        assert format_eta(95) == "1m 35s"
        clean = sanitize_filename('My Video: Part 1/2? *Best* "HD"')
        for bad in '<>:"/\\|?*':
            assert bad not in clean

    def test_storage_ready_and_finalize(self):
        with tempfile.TemporaryDirectory() as tmp:
            ensure_storage_ready(tmp, required_bytes=1024)
            src = os.path.join(tmp, "src.mp4")
            with open(src, "wb") as f:
                f.write(b"fake_video_bytes")
            out_dir = os.path.join(tmp, "downloads")
            dest1, _ = finalize_to_downloads(src, out_dir, "Test Video", "mp4")
            assert os.path.isfile(dest1)

            # Collision handling creates " (2)"
            src2 = os.path.join(tmp, "src2.mp4")
            with open(src2, "wb") as f:
                f.write(b"fake_video_bytes_2")
            dest2, _ = finalize_to_downloads(src2, out_dir, "Test Video", "mp4")
            assert os.path.isfile(dest2) and "(2)" in dest2

    def test_dependency_check(self):
        st = check_dependencies()
        assert st.ytdlp_installed is True
        assert st.ffmpeg_installed is True
        assert st.ffmpeg_codecs.get("mp3 (libmp3lame)") is True
        assert st.ffmpeg_codecs.get("opus (libopus)") is True


class TestAndroidFFmpegAndQuickJS:
    def test_extract_zip_preserving_symlinks_and_zip_slip_guard(self):
        import stat
        import zipfile
        from core.android_bridge import extract_zip_preserving_symlinks

        with tempfile.TemporaryDirectory() as tmp:
            zpath = os.path.join(tmp, "libs.zip")
            with zipfile.ZipFile(zpath, "w") as zf:
                zf.writestr("usr/lib/libavcodec.so.61.19.101", b"FAKE_SO")
                sym = zipfile.ZipInfo("usr/lib/libavcodec.so.61")
                sym.create_system = 3  # Unix
                sym.external_attr = (stat.S_IFLNK | 0o777) << 16
                zf.writestr(sym, "libavcodec.so.61.19.101")
                # Malicious Zip Slip entry must be ignored
                zf.writestr("../evil.so", b"NOPE")

            dest = os.path.join(tmp, "out")
            count = extract_zip_preserving_symlinks(zpath, dest)
            assert count == 2
            real_so = os.path.join(dest, "usr", "lib", "libavcodec.so.61.19.101")
            link_so = os.path.join(dest, "usr", "lib", "libavcodec.so.61")
            assert os.path.isfile(real_so)
            assert os.path.islink(link_so)
            assert os.readlink(link_so) == "libavcodec.so.61.19.101"
            assert not os.path.exists(os.path.join(tmp, "evil.so"))

    def test_build_js_runtime_opts_quickjs_and_fallback(self, monkeypatch):
        from core import extractor

        monkeypatch.setattr("core.constants.is_android", lambda: True)
        monkeypatch.setattr("shutil.which", lambda _name: None)
        monkeypatch.setattr("core.android_bridge.discover_android_qjs", lambda: "/data/app/lib/arm64/libqjs.so")
        opts = extractor.build_js_runtime_opts()
        assert opts["js_runtimes"]["quickjs"]["path"] == "/data/app/lib/arm64/libqjs.so"
        assert "ejs:github" in opts["remote_components"]

        monkeypatch.setattr("core.android_bridge.discover_android_qjs", lambda: None)
        fb = extractor.build_js_runtime_opts()
        assert "extractor_args" in fb and "youtube" in fb["extractor_args"]

    def test_submit_io_executes_off_main_thread(self):
        import threading
        from core.async_ops import submit_io

        main_tid = threading.get_ident()
        fut = submit_io(lambda: threading.get_ident())
        assert fut.result(timeout=5) != main_tid


class TestTouchOverlays:
    def test_status_banner_and_toast_pass_through_touches(self):
        from types import SimpleNamespace
        from ui.widgets import StatusBanner, ToastBar

        touch = SimpleNamespace(x=10.0, y=10.0, pos=(10.0, 10.0), button="left", is_touch=True, grab_list=[], push=lambda: None, pop=lambda: None)

        banner = StatusBanner(size=(300, 100), pos=(0, 0))
        assert banner.height == 0
        assert banner._label.height == 0
        assert banner.on_touch_down(touch) is False
        assert banner.on_touch_move(touch) is False
        assert banner.on_touch_up(touch) is False

        banner.show("Test error message", level="error")
        assert banner.height > 0
        assert banner._label.opacity == 1.0

        banner.hide()
        assert banner.height == 0
        assert banner._label.height == 0
        assert banner.opacity == 0.0
        assert banner.on_touch_down(touch) is False

        toast = ToastBar(size=(300, 44), pos=(0, 0))
        toast.show_message("Hello toast", level="info", duration=5.0)
        assert toast.opacity == 1.0
        assert toast.on_touch_down(touch) is False
        assert toast.on_touch_move(touch) is False
        assert toast.on_touch_up(touch) is False
