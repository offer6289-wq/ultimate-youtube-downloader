"""Data models for video metadata, streams, download tasks, history, and settings."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any, Optional


class DownloadMode(str, Enum):
    VIDEO_MERGE = "video_merge"     # Selected video + selected audio merged via FFmpeg
    VIDEO_ONLY = "video_only"       # Video stream only (or muxed progressive stream as-is)
    AUDIO_ONLY = "audio_only"       # Audio-only download with optional FFmpeg conversion


class DownloadStatus(str, Enum):
    QUEUED = "Queued"
    PREPARING = "Preparing"
    DOWNLOADING_VIDEO = "Downloading video"
    DOWNLOADING_AUDIO = "Downloading audio"
    MERGING = "Merging with FFmpeg"
    CONVERTING = "Converting audio"
    SAVING = "Saving to Downloads"
    PAUSED = "Paused"
    COMPLETED = "Completed"
    FAILED = "Failed"
    CANCELLED = "Cancelled"


@dataclass
class VideoFormat:
    format_id: str
    ext: str
    width: Optional[int]
    height: Optional[int]
    fps: Optional[float]
    vcodec: str
    acodec: str
    tbr: Optional[float]
    vbr: Optional[float]
    filesize: Optional[int]
    filesize_approx: Optional[int]
    format_note: str
    dynamic_range: str
    protocol: str
    resolution_label: str
    is_video_only: bool
    has_audio: bool

    @property
    def estimated_size(self) -> Optional[int]:
        return self.filesize or self.filesize_approx

    @property
    def codec_short(self) -> str:
        c = (self.vcodec or "unknown").lower()
        if c.startswith("avc1") or c.startswith("h264"):
            return "H.264"
        if c.startswith("hev1") or c.startswith("hvc1") or c.startswith("h265"):
            return "H.265/HEVC"
        if c.startswith("vp09") or c == "vp9":
            return "VP9"
        if c.startswith("vp8"):
            return "VP8"
        if c.startswith("av01") or c == "av1":
            return "AV1"
        if c == "none":
            return "none"
        return self.vcodec.split(".")[0].upper()

    @property
    def is_hls_or_dash(self) -> bool:
        p = (self.protocol or "").lower()
        return "m3u8" in p or "dash" in p

    def display_summary(self) -> str:
        parts = [self.resolution_label]
        if self.dynamic_range and self.dynamic_range.upper() not in ("SDR", ""):
            parts.append(self.dynamic_range.upper())
        if self.fps:
            fps_int = int(round(self.fps))
            parts.append(f"{fps_int}fps")
        parts.append(self.codec_short)
        parts.append(self.ext.upper())
        if self.is_video_only:
            parts.append("Video-only")
        else:
            parts.append("Video+Audio")
        return " • ".join(parts)


@dataclass
class AudioFormat:
    format_id: str
    ext: str
    acodec: str
    abr: Optional[float]
    asr: Optional[int]
    tbr: Optional[float]
    filesize: Optional[int]
    filesize_approx: Optional[int]
    language_code: str
    language_name: str
    format_note: str
    protocol: str
    language_preference: int = 0
    source_preference: int = 0
    is_original: bool = False
    is_dubbed: bool = False
    is_descriptive: bool = False

    @property
    def estimated_size(self) -> Optional[int]:
        return self.filesize or self.filesize_approx

    @property
    def bitrate_kbps(self) -> Optional[float]:
        return self.abr or self.tbr

    @property
    def codec_short(self) -> str:
        c = (self.acodec or "unknown").lower()
        if c.startswith("mp4a"):
            return "AAC"
        if c.startswith("opus"):
            return "Opus"
        if c.startswith("vorbis"):
            return "Vorbis"
        if c.startswith("mp3"):
            return "MP3"
        if c.startswith("ac-3") or c.startswith("ec-3"):
            return c.upper()
        if c.startswith("flac"):
            return "FLAC"
        if c == "none":
            return "none"
        return self.acodec.split(".")[0].upper()

    @property
    def is_hls_or_dash(self) -> bool:
        p = (self.protocol or "").lower()
        return "m3u8" in p or "dash" in p

    def display_summary(self) -> str:
        lang_tag = f"{self.language_name} ({self.language_code})" if self.language_code else self.language_name
        parts = [lang_tag]
        if self.format_note:
            note = self.format_note.strip()
            if note.lower() not in (self.language_name.lower(), "default"):
                parts.append(note)
        parts.append(self.codec_short)
        if self.bitrate_kbps:
            parts.append(f"{int(round(self.bitrate_kbps))} kbps")
        parts.append(self.ext.upper())
        return " • ".join(parts)


@dataclass
class VideoInfo:
    url: str
    video_id: str
    title: str
    channel: str
    channel_id: str
    duration: Optional[float]
    thumbnail_url: str
    upload_date: str
    view_count: Optional[int]
    description: str
    is_live: bool
    video_formats: list[VideoFormat] = field(default_factory=list)
    audio_formats: list[AudioFormat] = field(default_factory=list)
    raw_format_count: int = 0

    @property
    def available_languages(self) -> list[tuple[str, str]]:
        """Unique (language_code, language_name) pairs detected dynamically."""
        seen: dict[str, str] = {}
        for af in self.audio_formats:
            code = af.language_code or "und"
            if code not in seen:
                seen[code] = af.language_name or code
        return list(seen.items())

    @property
    def available_resolutions(self) -> list[int]:
        heights = sorted({vf.height for vf in self.video_formats if vf.height}, reverse=True)
        return heights


@dataclass
class ContainerDecision:
    container: str
    video_stream_copy: bool
    audio_stream_copy: bool
    needs_ffmpeg: bool
    audio_reencode_codec: Optional[str] = None
    explanation: str = ""


@dataclass
class DownloadTask:
    url: str
    title: str
    mode: DownloadMode
    video_id: str = ""
    thumbnail_url: str = ""
    channel: str = ""
    duration: Optional[float] = None
    video_format_id: Optional[str] = None
    video_format_label: str = ""
    audio_format_id: Optional[str] = None
    audio_format_label: str = ""
    audio_language: str = ""
    audio_output_format: str = "mp3"
    audio_quality: str = "best"
    embed_thumbnail: bool = False
    embed_metadata: bool = True
    output_dir: str = ""
    container_hint: Optional[str] = None
    task_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    created_at: float = field(default_factory=time.time)
    status: DownloadStatus = DownloadStatus.QUEUED
    progress: float = 0.0          # 0.0 .. 100.0
    speed_bps: Optional[float] = None
    eta_seconds: Optional[float] = None
    downloaded_bytes: int = 0
    total_bytes: Optional[int] = None
    status_message: str = "Waiting in queue..."
    error_message: str = ""
    output_path: str = ""
    final_uri: str = ""            # Android MediaStore/SAF content:// URI when applicable
    file_size_final: Optional[int] = None
    resume_supported: bool = True
    temp_dir: str = ""
    retry_count: int = 0

    def is_terminal(self) -> bool:
        return self.status in (
            DownloadStatus.COMPLETED,
            DownloadStatus.FAILED,
            DownloadStatus.CANCELLED,
        )

    def is_active(self) -> bool:
        return self.status in (
            DownloadStatus.PREPARING,
            DownloadStatus.DOWNLOADING_VIDEO,
            DownloadStatus.DOWNLOADING_AUDIO,
            DownloadStatus.MERGING,
            DownloadStatus.CONVERTING,
            DownloadStatus.SAVING,
        )


@dataclass
class HistoryEntry:
    task_id: str
    url: str
    title: str
    channel: str
    mode: str
    quality_summary: str
    audio_language: str
    output_path: str
    final_uri: str
    file_size: Optional[int]
    status: str
    completed_at: float
    thumbnail_url: str = ""
    error_message: str = ""
    duration: Optional[float] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "HistoryEntry":
        allowed = set(cls.__dataclass_fields__.keys())
        filtered = {k: v for k, v in data.items() if k in allowed}
        return cls(**filtered)


@dataclass
class AppSettings:
    download_dir: str = ""
    saf_tree_uri: str = ""
    default_audio_format: str = "mp3"
    default_audio_quality: str = "192"
    embed_metadata: bool = True
    embed_thumbnail: bool = False
    max_concurrent_downloads: int = 2
    keep_temp_on_failure: bool = False
    prefer_mp4_compatible: bool = False
    use_cookies_file: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppSettings":
        allowed = set(cls.__dataclass_fields__.keys())
        filtered = {k: v for k, v in data.items() if k in allowed}
        return cls(**filtered)


@dataclass
class DependencyStatus:
    python_version: str
    ytdlp_installed: bool
    ytdlp_version: str
    ffmpeg_installed: bool
    ffmpeg_path: str
    ffmpeg_version: str
    ffprobe_installed: bool
    ffprobe_path: str
    ffmpeg_codecs: dict[str, bool] = field(default_factory=dict)
    js_runtime: str = ""
    android_mode: bool = False
    android_api_level: int = 0
    platform_notes: list[str] = field(default_factory=list)
