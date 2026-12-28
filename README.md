# Ultimate YouTube Downloader

A complete, modular, dark-mode **YouTube Video & Audio Downloader** built with **Python 3**, **Kivy**, **yt-dlp**, and **FFmpeg** — designed to run on both **Android** (via Buildozer / python-for-android with `MediaStore.Downloads`, SAF fallback, and `libffmpeg.so`) and **Desktop** (Linux, macOS, Windows).

---

## Features

- **Modern Dark-Mode Responsive GUI**: Desktop sidebar navigation on wide screens (`>= 760dp`) and mobile top bar + bottom navigation on phones (`< 760dp`).
- **URL Analysis & Metadata**: Paste URL, Validate URL, Analyze via `yt-dlp` — shows thumbnail, title, channel, duration, view count, stream counts, and highest resolution.
- **Full Video Resolution Selector**: Displays ALL available video formats from `yt-dlp` (144p, 240p, 360p, 480p, 720p HD, 1080p Full HD, 1440p 2K, 2160p 4K, and higher when available), showing resolution, FPS, HDR, codec (`H.264`, `VP9`, `AV1`, `H.265/HEVC`), container, estimated size, HLS tag, and `Video-only` vs progressive indicator. Direct HTTPS streams are automatically prioritized ahead of HLS/`m3u8` duplicates.
- **Dynamic Multi-Language Audio Selector**: Dynamically detects ALL available audio streams from YouTube (zero hardcoded languages), displaying language name, BCP-47 code, codec, bitrate, format, estimated size, and `[Original]` / `[Dubbed]` / `[Descriptive]` tags with quick language filter chips.
- **Smart Video + Audio Merging (FFmpeg Stream Copy)**:
  - `H.264 / HEVC + AAC` -> **MP4** stream copy (`-c copy -movflags +faststart`).
  - `VP9 / AV1 + Opus` -> **WebM** stream copy (`-c copy`).
  - Mixed codecs (e.g. `H.264 + Opus`) -> **MKV** stream copy (zero quality loss) by default, or optional MP4 with AAC audio re-encode when *Prefer MP4-compatible merge* is enabled in Settings.
  - Deletes temporary intermediate files automatically on success or cancellation.
- **Audio-Only Downloader & Converter**: Export any selected language/stream to **MP3**, **M4A**, **AAC**, **WAV**, or **OPUS** with bitrate/quality presets (`Best`, `320`, `256`, `192`, `128`, `96`, `64 kbps`), metadata tagging, and optional cover-art embedding (MP3/M4A).
- **Downloads Folder Integration**:
  - **Android**: Saves directly to `/storage/emulated/0/Download/` via `MediaStore.Downloads` on Android 10+ (API 29+) with zero broad-storage permission required, runtime storage permissions on Android 9 and below, and **Storage Access Framework (SAF)** folder picker (`ACTION_OPEN_DOCUMENT_TREE`) fallback when restricted.
  - **Desktop**: Uses OS `~/Downloads` (or user-selected directory), checks free disk space and write permissions before starting, and handles filename collisions cleanly (`name (2).mp4`).
- **Non-Blocking Download Manager**: Threaded queue with real-time progress bar, percentage, speed, ETA, live status phase, **Pause / Resume** (`.part` HTTP Range resume), **Cancel** (terminates FFmpeg/yt-dlp & removes temp files), **Retry**, persistent **Download History**, **Open File**, and **Show Folder**.
- **Dependency Checker & Updater**: Inspects Python, `yt-dlp`, `FFmpeg`, `FFprobe`, key encoders (`libmp3lame`, `libopus`, `aac`, `pcm_s16le`, `copy`), and JS runtime (`deno`/`node`/`bun`/`qjs`). Includes an in-app **Update yt-dlp** button on desktop.
- **Comprehensive Error Handling**: Clean user-friendly messages for invalid URLs, private/age-restricted/members-only/geo-blocked/unavailable videos, bot-checks, HTTP 403/429, unsupported/empty streams, FFmpeg failures, missing dependencies, permission errors, and insufficient storage.

---

## Project Structure

```text
ultimate_youtube_downloader/
├── main.py                      # Entry point (desktop + Android)
├── requirements.txt             # Python dependencies
├── buildozer.spec               # Android APK build specification
├── core/
│   ├── constants.py             # App constants, codec compatibility rules, platform checks
│   ├── models.py                # Dataclasses for formats, tasks, history, settings
│   ├── errors.py                # Exception hierarchy & intelligent error classifier
│   ├── url_validator.py         # Strict YouTube URL validation & ID extraction
│   ├── android_bridge.py        # pyjnius bridge: MediaStore, SAF, permissions, FileProvider, libffmpeg.so
│   ├── dependency_manager.py    # Checks Python, yt-dlp, FFmpeg, FFprobe, codecs, JS runtime
│   ├── storage.py               # Downloads folder, disk space, permissions, open/reveal
│   ├── extractor.py             # yt-dlp metadata/formats/dynamic audio languages + container matcher
│   ├── downloader.py            # Real yt-dlp + FFmpeg download/merge/conversion/cancel/pause engine
│   ├── manager.py               # Threaded Download Manager + persistent JSON history/settings
│   └── utils.py                 # Formatting, sanitization, clipboard helpers
├── ui/
│   ├── theme.py                 # Dark-mode palette & rounded canvas helpers
│   ├── widgets.py               # Custom buttons, cards, progress bars, badges, toasts, dialogs
│   ├── app.py                   # Responsive shell (sidebar on desktop, bottom bar on mobile)
│   └── views/
│       ├── analyze_view.py      # URL input, metadata, video/audio format pickers, downloads
│       ├── downloads_view.py    # Live queue & persistent download history
│       └── settings_view.py     # Dependencies, yt-dlp updater, storage/SAF, preferences
├── android/
│   ├── ANDROID_SETUP.md         # Architecture analysis & APK build guide
│   ├── setup_ffmpeg_android.sh  # Prepares libs/<abi>/libffmpeg.so & FileProvider resources
│   ├── file_paths.xml           # Android FileProvider paths XML
│   └── manifest_additions.md    # extractNativeLibs, FileProvider, and Android 11+ <queries>
├── .github/workflows/
│   └── build-apk.yml            # GitHub Actions CI workflow to build debug APK
├── assets/
│   ├── icon.png                 # App icon (512x512)
│   └── presplash.png            # Android splash screen (1080x1920)
└── tests/
    ├── test_unit.py             # Unit tests (URL, extractor, containers, errors, storage)
    ├── test_e2e_local.py        # Deterministic real yt-dlp HTTP + FFmpeg E2E tests
    └── test_integration.py      # Live YouTube integration test (run on residential/mobile IP)
```

---

## Quick Start (Desktop)

### 1. Install FFmpeg
- **Ubuntu / Debian:** `sudo apt update && sudo apt install -y ffmpeg xclip`
- **macOS:** `brew install ffmpeg`
- **Windows:** `winget install Gyan.FFmpeg`

### 2. Install Python dependencies
```bash
pip install -r requirements.txt
```

### 3. Run the application
```bash
python3 main.py
```

---

## Android APK Build

See [android/ANDROID_SETUP.md](android/ANDROID_SETUP.md) for the complete architecture comparison (Kivy + Buildozer vs Chaquopy vs Termux), Android platform limitation notes, and step-by-step instructions to bundle `libffmpeg.so` and build the APK locally or via GitHub Actions (`.github/workflows/build-apk.yml`).

Quick build summary (Ubuntu/WSL2):
```bash
./android/setup_ffmpeg_android.sh
# Place arm64-v8a libffmpeg.so in libs/arm64-v8a/libffmpeg.so
# Uncomment android.add_libs_* and android.add_resources in buildozer.spec
pip install --upgrade buildozer cython
buildozer -v android debug
```

---

## Running Tests

```bash
# 20 unit tests (URL validation, dynamic languages, container matcher, errors, storage, deps)
pytest -v tests/test_unit.py

# Real end-to-end yt-dlp HTTP + FFmpeg merge/conversion/cancel/history tests
python3 tests/test_e2e_local.py

# Live YouTube integration test (best run from a residential/mobile IP to avoid datacenter 429)
python3 tests/test_integration.py
```
