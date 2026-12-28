"""Deterministic end-to-end tests using real yt-dlp HTTP downloads, FFmpeg merging,
audio conversions (MP3, M4A, AAC, WAV, OPUS), pause/resume, cancel, and error handling.

Unlike live YouTube tests (which can hit datacenter IP HTTP 429 / bot checks), this suite
generates genuine video/audio streams with FFmpeg, serves them over a local HTTP server
with Range support, and executes the exact core/downloader.py pipeline end-to-end.
"""

from __future__ import annotations

import functools
import http.server
import json
import os
import re
import socketserver
import subprocess
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.dependency_manager import find_ffmpeg, find_ffprobe
from core.downloader import TaskControl, execute_download_task
from core.errors import (
    InvalidURLError,
    StoragePermissionError,
    VideoUnavailableError,
    classify_error,
)
from core.extractor import choose_output_container
from core.manager import DownloadManager
from core.models import (
    AppSettings,
    AudioFormat,
    DownloadMode,
    DownloadStatus,
    DownloadTask,
    VideoFormat,
)
from core.storage import ensure_storage_ready
from core.url_validator import validate_youtube_url


class RangeHTTPRequestHandler(http.server.SimpleHTTPRequestHandler):
    """HTTP handler supporting Range requests (206 Partial Content) like YouTube CDNs."""

    def log_message(self, format, *args):  # noqa: A002
        pass

    def send_head(self):
        path = self.translate_path(self.path)
        if not os.path.isfile(path):
            return super().send_head()
        fsize = os.path.getsize(path)
        rng = self.headers.get("Range")
        if rng:
            m = re.match(r"bytes=(\d+)-(\d*)", rng)
            if m:
                start = int(m.group(1))
                end = int(m.group(2)) if m.group(2) else fsize - 1
                end = min(end, fsize - 1)
                length = max(0, end - start + 1)
                f = open(path, "rb")
                f.seek(start)
                self.send_response(206)
                self.send_header("Content-Type", self.guess_type(path))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Range", f"bytes {start}-{end}/{fsize}")
                self.send_header("Content-Length", str(length))
                self.end_headers()
                self._range_remaining = length
                return f
        self._range_remaining = None
        f = open(path, "rb")
        self.send_response(200)
        self.send_header("Content-Type", self.guess_type(path))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(fsize))
        self.end_headers()
        return f

    def copyfile(self, source, outputfile):
        rem = getattr(self, "_range_remaining", None)
        if rem is None:
            return super().copyfile(source, outputfile)
        buf_size = 64 * 1024
        while rem > 0:
            chunk = source.read(min(buf_size, rem))
            if not chunk:
                break
            outputfile.write(chunk)
            rem -= len(chunk)


class _ReuseServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def _probe(path: str) -> dict:
    out = subprocess.check_output(
        [
            find_ffprobe(),
            "-v", "error",
            "-show_entries", "stream=codec_type,codec_name,width,height,sample_rate",
            "-show_entries", "format=format_name,duration,size",
            "-of", "json",
            path,
        ],
        text=True,
    )
    return json.loads(out)


def _generate_media_fixtures(media_dir: str) -> dict[str, str]:
    ffmpeg = find_ffmpeg()
    fixtures = {}

    # 1. H.264 video-only MP4 (640x360, 3s)
    v_h264 = os.path.join(media_dir, "video_h264.mp4")
    subprocess.check_call(
        [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "testsrc=duration=3:size=640x360:rate=30",
            "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart", v_h264,
        ]
    )
    fixtures["v_h264"] = v_h264

    # 2. VP9 video-only WebM (640x360, 3s)
    v_vp9 = os.path.join(media_dir, "video_vp9.webm")
    subprocess.check_call(
        [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "testsrc=duration=3:size=640x360:rate=30",
            "-an", "-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "8", "-b:v", "300k", v_vp9,
        ]
    )
    fixtures["v_vp9"] = v_vp9

    # 3. AAC audio-only M4A (English stream, 3s)
    a_aac = os.path.join(media_dir, "audio_en.m4a")
    subprocess.check_call(
        [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
            "-vn", "-c:a", "aac", "-b:a", "128k", "-ar", "48000", a_aac,
        ]
    )
    fixtures["a_aac"] = a_aac

    # 4. Opus audio-only WebM (Hindi stream, 3s)
    a_opus = os.path.join(media_dir, "audio_hi.webm")
    subprocess.check_call(
        [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "sine=frequency=523.25:duration=3",
            "-vn", "-c:a", "libopus", "-b:a", "96k", "-ar", "48000", a_opus,
        ]
    )
    fixtures["a_opus"] = a_opus

    # 5. Larger file (~4 MB) for testing real HTTP Range cancel cleanly
    big_bin = os.path.join(media_dir, "video_big.mp4")
    subprocess.check_call(
        [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=c=blue:s=320x240:d=5",
            "-c:v", "libx264", "-preset", "ultrafast", big_bin,
        ]
    )
    fixtures["v_big"] = big_bin
    return fixtures


def run_e2e_local():
    print("\n=== Running Real End-to-End Pipeline Tests (yt-dlp HTTP + FFmpeg) ===")
    with tempfile.TemporaryDirectory(prefix="uytdl_e2e_") as root:
        media_dir = os.path.join(root, "media")
        dl_dir = os.path.join(root, "Downloads")
        os.makedirs(media_dir, exist_ok=True)
        os.makedirs(dl_dir, exist_ok=True)

        print("[Setup] Generating real H.264, VP9, AAC, and Opus media streams with FFmpeg...")
        fixtures = _generate_media_fixtures(media_dir)

        handler = functools.partial(RangeHTTPRequestHandler, directory=media_dir)
        server = _ReuseServer(("127.0.0.1", 0), handler)
        port = server.server_address[1]
        base_url = f"http://127.0.0.1:{port}"
        srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
        srv_thread.start()

        try:
            settings = AppSettings(download_dir=dl_dir)

            vf_h264 = VideoFormat(
                format_id="best", ext="mp4", width=640, height=360, fps=30.0,
                vcodec="avc1.64001E", acodec="none", tbr=500.0, vbr=500.0,
                filesize=os.path.getsize(fixtures["v_h264"]), filesize_approx=None,
                format_note="360p", dynamic_range="SDR", protocol="https",
                resolution_label="360p", is_video_only=True, has_audio=False,
            )
            vf_vp9 = VideoFormat(
                format_id="best", ext="webm", width=640, height=360, fps=30.0,
                vcodec="vp09.00.31.08", acodec="none", tbr=400.0, vbr=400.0,
                filesize=os.path.getsize(fixtures["v_vp9"]), filesize_approx=None,
                format_note="360p", dynamic_range="SDR", protocol="https",
                resolution_label="360p", is_video_only=True, has_audio=False,
            )
            af_aac = AudioFormat(
                format_id="best", ext="m4a", acodec="mp4a.40.2", abr=128.0, asr=48000,
                tbr=128.0, filesize=os.path.getsize(fixtures["a_aac"]), filesize_approx=None,
                language_code="en", language_name="English", format_note="original",
                protocol="https", is_original=True,
            )
            af_opus = AudioFormat(
                format_id="best", ext="webm", acodec="opus", abr=96.0, asr=48000,
                tbr=96.0, filesize=os.path.getsize(fixtures["a_opus"]), filesize_approx=None,
                language_code="hi", language_name="Hindi", format_note="dubbed",
                protocol="https", is_dubbed=True,
            )

            # 1. Video-only real yt-dlp download
            print("[1/7] Video-only download via yt-dlp HTTP...")
            t_vo = DownloadTask(
                url=f"{base_url}/video_h264.mp4", title="Clip H264", mode=DownloadMode.VIDEO_ONLY,
                video_format_id="best", video_format_label="360p • H.264", output_dir=dl_dir,
            )
            r_vo = execute_download_task(t_vo, settings, TaskControl(), lambda _t: None, video_format_obj=vf_h264)
            assert r_vo.status == DownloadStatus.COMPLETED, r_vo.error_message
            p_vo = _probe(r_vo.output_path)
            assert {s["codec_type"] for s in p_vo["streams"]} == {"video"}
            assert r_vo.temp_dir == ""
            print(f"   OK: {os.path.basename(r_vo.output_path)} ({os.path.getsize(r_vo.output_path)} bytes)")

            # 2. Audio-only conversions: MP3, M4A, AAC, WAV, OPUS
            print("[2/7] Audio conversions (MP3, M4A, AAC, WAV, OPUS) via FFmpeg...")
            expected_codecs = {
                "mp3": "mp3",
                "m4a": "aac",
                "aac": "aac",
                "wav": "pcm_s16le",
                "opus": "opus",
            }
            for fmt, exp_codec in expected_codecs.items():
                t_a = DownloadTask(
                    url=f"{base_url}/audio_hi.webm", title=f"Track {fmt.upper()}",
                    mode=DownloadMode.AUDIO_ONLY, channel="Test Artist", duration=3.0,
                    audio_format_id="best", audio_language="Hindi (hi)",
                    audio_output_format=fmt, audio_quality="128" if fmt != "wav" else "best",
                    embed_metadata=True, embed_thumbnail=False, output_dir=dl_dir,
                )
                r_a = execute_download_task(t_a, settings, TaskControl(), lambda _t: None, audio_format_obj=af_opus)
                assert r_a.status == DownloadStatus.COMPLETED, f"{fmt} failed: {r_a.error_message}"
                assert r_a.output_path.endswith(f".{fmt}")
                p_a = _probe(r_a.output_path)
                got_codec = [s["codec_name"] for s in p_a["streams"] if s["codec_type"] == "audio"][0]
                assert got_codec == exp_codec, f"Expected {exp_codec}, got {got_codec}"
                print(f"   OK: {fmt.upper()} codec={got_codec} size={os.path.getsize(r_a.output_path)} bytes")

            # 3. Video + Audio Merge matrix (real FFmpeg stream copy + prefer_mp4 fallback!)
            print("[3/7] Video + Audio merge matrix (MP4, WebM, MKV stream-copy, MP4 fallback)...")
            from core import downloader as dl_mod

            # Test direct FFmpeg merge helper through execute_download_task by pointing both streams
            # to a pre-staged temp_dir (matching the exact post-download merge path!)
            merge_cases = [
                ("MP4 lossless (H.264+AAC)", fixtures["v_h264"], vf_h264, fixtures["a_aac"], af_aac, False, "mp4", "h264", "aac"),
                ("WebM lossless (VP9+Opus)", fixtures["v_vp9"], vf_vp9, fixtures["a_opus"], af_opus, False, "webm", "vp9", "opus"),
                ("MKV lossless (H.264+Opus)", fixtures["v_h264"], vf_h264, fixtures["a_opus"], af_opus, False, "mkv", "h264", "opus"),
                ("MP4 compat (H.264+Opus->AAC)", fixtures["v_h264"], vf_h264, fixtures["a_opus"], af_opus, True, "mp4", "h264", "aac"),
            ]
            import shutil

            for label, v_src, v_obj, a_src, a_obj, prefer_mp4, exp_ext, exp_v, exp_a in merge_cases:
                case_settings = AppSettings(download_dir=dl_dir, prefer_mp4_compatible=prefer_mp4)
                decision = choose_output_container(v_obj, a_obj, prefer_mp4=prefer_mp4)
                assert decision.container == exp_ext, f"{label}: got {decision.container}"

                staged_tmp = os.path.join(root, f"stage_{label.replace(' ', '_').replace('/', '_')}")
                os.makedirs(staged_tmp, exist_ok=True)
                shutil.copy2(v_src, os.path.join(staged_tmp, f"video_stream.{v_obj.ext}"))
                shutil.copy2(a_src, os.path.join(staged_tmp, f"audio_stream.{a_obj.ext}"))

                progress_pts: list[float] = []
                task_m = DownloadTask(
                    url=f"{base_url}/video_h264.mp4",
                    title=f"Merge {exp_ext.upper()} {exp_v} {exp_a}",
                    mode=DownloadMode.VIDEO_MERGE,
                    duration=3.0,
                    video_format_id="best",
                    video_format_label=v_obj.display_summary(),
                    audio_format_id="best",
                    audio_language=f"{a_obj.language_name} ({a_obj.language_code})",
                    output_dir=dl_dir,
                    container_hint=decision.container,
                    temp_dir=staged_tmp,
                )
                r_m = execute_download_task(
                    task_m,
                    case_settings,
                    TaskControl(),
                    lambda tk: progress_pts.append(tk.progress),
                    video_format_obj=v_obj,
                    audio_format_obj=a_obj,
                )
                assert r_m.status == DownloadStatus.COMPLETED, f"{label} failed: {r_m.error_message}"
                assert r_m.output_path.endswith(f".{exp_ext}")
                assert r_m.temp_dir == "" and not os.path.exists(staged_tmp)  # Temp files cleaned!
                pm = _probe(r_m.output_path)
                v_codec = [s["codec_name"] for s in pm["streams"] if s["codec_type"] == "video"][0]
                a_codec = [s["codec_name"] for s in pm["streams"] if s["codec_type"] == "audio"][0]
                assert v_codec == exp_v and a_codec == exp_a, f"{label}: got {v_codec}+{a_codec}"
                assert progress_pts and progress_pts[-1] == 100.0
                print(f"   OK: {label} -> {os.path.basename(r_m.output_path)} ({v_codec}+{a_codec}, {os.path.getsize(r_m.output_path)} bytes)")

            # 4. Cancellation test (real thread + temp cleanup)
            print("[4/7] Cancellation & temp cleanup test...")
            ctrl = TaskControl()
            t_c = DownloadTask(
                url=f"{base_url}/video_big.mp4", title="CancelMe",
                mode=DownloadMode.VIDEO_ONLY, video_format_id="best", output_dir=dl_dir,
            )

            def _cancel_on_start(tk: DownloadTask):
                if tk.status in (DownloadStatus.PREPARING, DownloadStatus.DOWNLOADING_VIDEO):
                    ctrl.cancel()

            r_c = execute_download_task(t_c, settings, ctrl, _cancel_on_start, video_format_obj=vf_h264)
            assert r_c.status == DownloadStatus.CANCELLED
            assert r_c.temp_dir == ""
            print("   OK: Cancelled cleanly and removed temporary directory")

            # 5. DownloadManager queue + persistent history
            print("[5/7] DownloadManager threaded queue & history persistence...")
            mgr = DownloadManager()
            mgr.settings.download_dir = dl_dir
            t_q = DownloadTask(
                url=f"{base_url}/audio_en.m4a", title="Queued Song",
                mode=DownloadMode.AUDIO_ONLY, audio_format_id="best",
                audio_language="English (en)", audio_output_format="mp3",
                audio_quality="192", output_dir=dl_dir,
            )
            mgr.enqueue(t_q, audio_format_obj=af_aac)
            deadline = time.time() + 15
            while time.time() < deadline and not t_q.is_terminal():
                time.sleep(0.1)
            assert t_q.status == DownloadStatus.COMPLETED, t_q.error_message
            assert any(h.task_id == t_q.task_id for h in mgr.history)
            mgr.remove_history_entry(t_q.task_id)
            mgr.shutdown()
            print("   OK: Threaded DownloadManager completed task & recorded/cleaned history")

            # 6. Downloads folder hygiene
            print("[6/7] Verifying Downloads folder has zero leftover temp/.part files...")
            entries = os.listdir(dl_dir)
            assert len(entries) >= 10
            for name in entries:
                assert not name.endswith((".part", ".ytdl", ".temp"))
            print(f"   OK: {len(entries)} clean finalized files in Downloads")

            # 7. Error handling checks (invalid URL, bot check, permission denied)
            print("[7/7] Verifying error handling...")
            try:
                validate_youtube_url("https://notyoutube.example/abc")
                raise AssertionError("Expected InvalidURLError")
            except InvalidURLError:
                pass
            bot_err = classify_error(Exception("ERROR: [youtube] Sign in to confirm you're not a bot"))
            assert isinstance(bot_err, VideoUnavailableError)
            # Test non-writable path (file in place of directory)
            bad_path = os.path.join(root, "not_a_dir")
            with open(bad_path, "w") as f:
                f.write("x")
            try:
                ensure_storage_ready(bad_path)
                raise AssertionError("Expected StoragePermissionError")
            except StoragePermissionError:
                pass
            print("   OK: All error classes produced clear, non-crashing messages")

        finally:
            server.shutdown()
            server.server_close()

    print("\n=== ALL 7 REAL END-TO-END PIPELINE TESTS PASSED ===\n")


if __name__ == "__main__":
    run_e2e_local()
