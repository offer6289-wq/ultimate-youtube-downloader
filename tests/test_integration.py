"""Live integration tests using real YouTube URLs, yt-dlp, and FFmpeg."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.dependency_manager import find_ffprobe
from core.downloader import TaskControl, execute_download_task
from core.errors import InvalidURLError, VideoUnavailableError
from core.extractor import analyze_url, choose_output_container
from core.models import AppSettings, DownloadMode, DownloadStatus, DownloadTask

# "Me at the zoo" — iconic 19-second public YouTube video, tiny & fast for real tests
TEST_VIDEO_URL = "https://www.youtube.com/watch?v=jNQXAC9IVRw"


def _probe_streams(filepath: str) -> dict:
    ffprobe = find_ffprobe()
    out = subprocess.check_output(
        [
            ffprobe,
            "-v", "error",
            "-show_entries", "stream=codec_type,codec_name,width,height,sample_rate",
            "-show_entries", "format=format_name,duration,size",
            "-of", "json",
            filepath,
        ],
        text=True,
    )
    return json.loads(out)


def run_all_integration_tests():
    print("\n=== Running Live Integration Tests (yt-dlp + FFmpeg) ===")
    with tempfile.TemporaryDirectory(prefix="uytdl_int_") as out_dir:
        settings = AppSettings(download_dir=out_dir)

        # 1. URL analysis & metadata
        print("[1/10] Testing URL analysis...")
        info = analyze_url(TEST_VIDEO_URL)
        assert info.video_id == "jNQXAC9IVRw"
        assert "zoo" in info.title.lower()
        assert info.duration and info.duration > 10
        assert info.channel
        print(f"   OK: '{info.title}' by {info.channel} ({info.duration}s)")

        # 2. Resolution detection
        print("[2/10] Testing available resolution detection...")
        assert len(info.video_formats) >= 1
        print(f"   OK: {len(info.video_formats)} video formats, resolutions={info.available_resolutions}")
        for vf in info.video_formats[:6]:
            print(f"      - id={vf.format_id}: {vf.display_summary()}")

        # 3. Audio language detection
        print("[3/10] Testing audio language detection...")
        assert len(info.audio_formats) >= 1
        print(f"   OK: {len(info.audio_formats)} audio formats, languages={info.available_languages}")
        for af in info.audio_formats[:5]:
            print(f"      - id={af.format_id}: {af.display_summary()}")

        video_only_direct = [v for v in info.video_formats if v.is_video_only and not v.is_hls_or_dash]
        video_only_candidates = video_only_direct or [v for v in info.video_formats if v.is_video_only]
        vid_fmt = video_only_candidates[-1] if video_only_candidates else info.video_formats[-1]
        aud_fmt = info.audio_formats[0]

        # 4. Video-only download
        print(f"[4/10] Testing video-only download (format {vid_fmt.format_id})...")
        t_vo = DownloadTask(
            url=TEST_VIDEO_URL,
            title=f"{info.title} vo_test",
            mode=DownloadMode.VIDEO_ONLY,
            video_id=info.video_id,
            channel=info.channel,
            duration=info.duration,
            video_format_id=vid_fmt.format_id,
            video_format_label=vid_fmt.display_summary(),
            output_dir=out_dir,
        )
        res_vo = execute_download_task(t_vo, settings, TaskControl(), lambda _t: None, video_format_obj=vid_fmt)
        assert res_vo.status == DownloadStatus.COMPLETED, f"Video-only failed: {res_vo.error_message}"
        assert os.path.isfile(res_vo.output_path) and os.path.getsize(res_vo.output_path) > 10_000
        assert res_vo.temp_dir == ""  # Temp cleaned!
        print(f"   OK: Saved {res_vo.output_path} ({os.path.getsize(res_vo.output_path)} bytes)")

        # 5. Separate audio download (M4A / OPUS)
        print(f"[5/10] Testing separate audio download (format {aud_fmt.format_id} -> M4A)...")
        t_m4a = DownloadTask(
            url=TEST_VIDEO_URL,
            title=f"{info.title} aud_m4a",
            mode=DownloadMode.AUDIO_ONLY,
            video_id=info.video_id,
            channel=info.channel,
            duration=info.duration,
            audio_format_id=aud_fmt.format_id,
            audio_language=aud_fmt.language_name,
            audio_output_format="m4a",
            audio_quality="best",
            output_dir=out_dir,
        )
        res_m4a = execute_download_task(t_m4a, settings, TaskControl(), lambda _t: None, audio_format_obj=aud_fmt)
        assert res_m4a.status == DownloadStatus.COMPLETED, f"M4A failed: {res_m4a.error_message}"
        probe_m4a = _probe_streams(res_m4a.output_path)
        assert any(s["codec_type"] == "audio" for s in probe_m4a["streams"])
        print(f"   OK: Saved {os.path.basename(res_m4a.output_path)} ({probe_m4a['streams'][0]['codec_name']})")

        # 6. Video + Audio merging (stream copy!)
        decision = choose_output_container(vid_fmt, aud_fmt)
        print(f"[6/10] Testing video+audio merge ({vid_fmt.format_id}+{aud_fmt.format_id} -> {decision.container.upper()})...")
        progress_log: list[float] = []
        t_merge = DownloadTask(
            url=TEST_VIDEO_URL,
            title=f"{info.title} merged_test",
            mode=DownloadMode.VIDEO_MERGE,
            video_id=info.video_id,
            channel=info.channel,
            duration=info.duration,
            video_format_id=vid_fmt.format_id,
            video_format_label=vid_fmt.display_summary(),
            audio_format_id=aud_fmt.format_id,
            audio_language=aud_fmt.language_name,
            output_dir=out_dir,
            container_hint=decision.container,
        )
        res_merge = execute_download_task(
            t_merge,
            settings,
            TaskControl(),
            lambda tk: progress_log.append(tk.progress),
            video_format_obj=vid_fmt,
            audio_format_obj=aud_fmt,
        )
        assert res_merge.status == DownloadStatus.COMPLETED, f"Merge failed: {res_merge.error_message}"
        probe_m = _probe_streams(res_merge.output_path)
        types = {s["codec_type"] for s in probe_m["streams"]}
        assert "video" in types and "audio" in types, f"Missing merged streams: {probe_m}"
        assert res_merge.temp_dir == ""
        assert max(progress_log) == 100.0 and len(progress_log) >= 4
        print(f"   OK: Merged {os.path.basename(res_merge.output_path)} with streams={types}, progress_updates={len(progress_log)}")

        # 7. Audio conversions: MP3, WAV, OPUS, AAC
        print("[7/10] Testing audio conversions (MP3, WAV, OPUS, AAC)...")
        for fmt, qual in (("mp3", "192"), ("wav", "best"), ("opus", "128"), ("aac", "128")):
            t_conv = DownloadTask(
                url=TEST_VIDEO_URL,
                title=f"{info.title} conv_{fmt}",
                mode=DownloadMode.AUDIO_ONLY,
                video_id=info.video_id,
                channel=info.channel,
                duration=info.duration,
                audio_format_id=aud_fmt.format_id,
                audio_language=aud_fmt.language_name,
                audio_output_format=fmt,
                audio_quality=qual,
                embed_metadata=True,
                embed_thumbnail=(fmt == "mp3"),
                thumbnail_url=info.thumbnail_url,
                output_dir=out_dir,
            )
            res_c = execute_download_task(t_conv, settings, TaskControl(), lambda _t: None, audio_format_obj=aud_fmt)
            assert res_c.status == DownloadStatus.COMPLETED, f"{fmt} failed: {res_c.error_message}"
            assert res_c.output_path.endswith(f".{fmt}")
            probe_c = _probe_streams(res_c.output_path)
            assert any(s["codec_type"] == "audio" for s in probe_c["streams"])
            print(f"   OK: {fmt.upper()} -> {os.path.basename(res_c.output_path)} ({os.path.getsize(res_c.output_path)} bytes)")

        # 8. Downloads folder integration
        print("[8/10] Verifying Downloads folder integration...")
        files = os.listdir(out_dir)
        assert len(files) >= 6
        print(f"   OK: {len(files)} finalized media files cleanly stored in target Downloads folder (no stray temp files)")
        for fn in files:
            assert not fn.endswith((".part", ".ytdl", ".temp"))

        # 9. Download cancellation
        print("[9/10] Testing download cancellation & temp cleanup...")
        ctrl = TaskControl()
        t_cancel = DownloadTask(
            url=TEST_VIDEO_URL,
            title="cancel_test",
            mode=DownloadMode.VIDEO_MERGE,
            video_format_id=vid_fmt.format_id,
            audio_format_id=aud_fmt.format_id,
            output_dir=out_dir,
        )
        cancelled_holder = []

        def _on_upd(tk: DownloadTask):
            if tk.status in (DownloadStatus.DOWNLOADING_VIDEO, DownloadStatus.PREPARING):
                ctrl.cancel()

        def _run_cancel():
            cancelled_holder.append(
                execute_download_task(t_cancel, settings, ctrl, _on_upd, video_format_obj=vid_fmt, audio_format_obj=aud_fmt)
            )

        th = threading.Thread(target=_run_cancel)
        th.start()
        th.join(timeout=20)
        assert cancelled_holder and cancelled_holder[0].status == DownloadStatus.CANCELLED
        assert cancelled_holder[0].temp_dir == ""
        print("   OK: Cancellation stopped cleanly and removed temp directory")

        # 10. Error handling (invalid URL & unavailable video)
        print("[10/10] Testing error handling...")
        try:
            analyze_url("https://example.com/not-youtube")
            raise AssertionError("Should have raised InvalidURLError")
        except InvalidURLError as e:
            print(f"   OK: Invalid URL caught -> '{e.user_message}'")

        try:
            analyze_url("https://www.youtube.com/watch?v=00000000000")
            raise AssertionError("Should have raised VideoUnavailableError")
        except VideoUnavailableError as e:
            print(f"   OK: Unavailable video caught -> '{e.user_message}'")

        # Non-existent format id handling
        t_bad_fmt = DownloadTask(
            url=TEST_VIDEO_URL,
            title="bad_fmt",
            mode=DownloadMode.VIDEO_ONLY,
            video_format_id="999999",
            output_dir=out_dir,
        )
        res_bad = execute_download_task(t_bad_fmt, settings, TaskControl(), lambda _t: None)
        assert res_bad.status == DownloadStatus.FAILED and res_bad.error_message
        print(f"   OK: Unsupported format caught -> '{res_bad.error_message}'")

    print("\n=== ALL 10 LIVE INTEGRATION TESTS PASSED ===\n")


if __name__ == "__main__":
    run_all_integration_tests()
