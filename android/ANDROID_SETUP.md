# Android Architecture Analysis & APK Build Guide

## 1. Architecture Decision (Python + yt-dlp + FFmpeg on Android)

We evaluated the three practical ways to run **Python + yt-dlp + FFmpeg** on Android:

| Architecture | Pros | Cons | Verdict |
|---|---|---|---|
| **Kivy + Buildozer (p4a) + `libffmpeg.so`** *(Chosen)* | Single 100% Python codebase for both Desktop & Android; `yt-dlp` is pure Python and runs natively; direct Android API access via `pyjnius` (`MediaStore.Downloads`, SAF `ACTION_OPEN_DOCUMENT_TREE`, runtime permissions, `Intent.ACTION_VIEW`); dark modern custom UI; clean CI builds on Linux/GitHub Actions. | Initial Buildozer APK compile takes ~15–25 min; background execution in Doze mode requires an Android foreground service. | **Best balance** for a Python-first cross-platform GUI app that genuinely runs on Android and desktop. |
| **Chaquopy (Kotlin UI + embedded Python) + `youtubedl-android`** | Native Material 3 UI, native ForegroundService & WorkManager, easiest Google Play / Android 14–16 compliance, built-in `libffmpeg.so` + JS engine support. | Requires maintaining a separate Kotlin/Gradle project in addition to Python GUI. | Great production upgrade path — our `core/` engine (`extractor.py`, `downloader.py`, `url_validator.py`) is completely UI-independent and can drop directly into Chaquopy! |
| **Termux + Python CLI/Web** | Zero APK build; instant `pkg install ffmpeg python && pip install yt-dlp`; native updates. | Requires users to install Termux separately; not a standalone APK. | Best zero-build power-user fallback. |

## 2. How This App Handles Android Restrictions Properly

1. **Downloads Folder (`/storage/emulated/0/Download/`)**
   - **Android 10+ (API 29–35):** Uses `MediaStore.Downloads.EXTERNAL_CONTENT_URI` with `RELATIVE_PATH = Environment.DIRECTORY_DOWNLOADS` and `IS_PENDING` atomic publishing (`core/android_bridge.py`). Files land directly in `/storage/emulated/0/Download/` without needing `MANAGE_EXTERNAL_STORAGE`!
   - **Android 9 and below (API ≤ 28):** Requests `WRITE_EXTERNAL_STORAGE` runtime permission, writes to `/storage/emulated/0/Download/`, and triggers `MediaScannerConnection.scanFile`.
   - **Restricted / Custom Folders:** Includes Android **Storage Access Framework (SAF)** integration (`Intent.ACTION_OPEN_DOCUMENT_TREE` with persisted URI permissions).

2. **FFmpeg Execution on Android 10+ (W^X SELinux Policy)**
   - Executing binaries from `/data/data/<pkg>/files/` is blocked on Android 10+.
   - `core/android_bridge.py` searches `applicationInfo.nativeLibraryDir/libffmpeg.so` first (extracted with `+x` permission when `android:extractNativeLibs="true"`), then checks fallback locations including Termux.

3. **Opening Downloaded Files**
   - Uses `MediaStore` / `SAF` `content://` URIs directly with `Intent.ACTION_VIEW` + `FLAG_GRANT_READ_URI_PERMISSION`, avoiding `FileUriExposedException`. Falls back to `androidx.core.content.FileProvider` using `android/file_paths.xml`.

4. **Known Android Platform Limitations (Honest Disclosure)**
   - **In-app `pip install --upgrade yt-dlp`:** Inside a compiled APK, site-packages are read-only; update `yt-dlp` by rebuilding the APK or shipping a custom user-site wheel updater.
   - **YouTube JavaScript challenges (`n`-sig / EJS):** Newer YouTube clients sometimes require a JS runtime (`deno`/`node`/`quickjs`) for all high-res formats. On desktop, `core/extractor.py` automatically detects `deno`, `node`, `bun`, or `qjs`. On Android, bundling QuickJS (`libqjs.so`) or relying on mobile client extractors in `yt-dlp` may be needed for certain videos.
   - **Background downloads when screen is off:** Android Doze mode may throttle sockets when the app is backgrounded without an Android `ForegroundService` (which can be added in Buildozer via `android.add_src` or `service`).
   - **Pause & Resume:** Works reliably via HTTP Range (`.part` files) for progressive streams. For fragmented HLS/DASH streams, resuming may re-fetch the current fragment.

## 3. Building the Android APK (Step-by-Step)

### Prerequisites (Ubuntu 22.04 / 24.04 or WSL2)
```bash
sudo apt update
sudo apt install -y git zip unzip openjdk-17-jdk python3-pip autoconf libtool \
    pkg-config zlib1g-dev libncurses5-dev libncursesw5-dev libtinfo5 cmake \
    libffi-dev libssl-dev
pip install --upgrade buildozer cython
```

### Step 1: Prepare FFmpeg Android native binary (`libffmpeg.so`)
```bash
chmod +x android/setup_ffmpeg_android.sh
./android/setup_ffmpeg_android.sh
```
Place your verified `arm64-v8a` (and optionally `armeabi-v7a`) `libffmpeg.so` into `libs/arm64-v8a/libffmpeg.so`.
Then uncomment these lines in `buildozer.spec`:
```ini
android.add_libs_arm64_v8a = libs/arm64-v8a/*.so
android.add_libs_armeabi_v7a = libs/armeabi-v7a/*.so
android.add_resources = android_res
```

### Step 2: Build the Debug APK
```bash
buildozer -v android debug
```
Output APK: `bin/ultimateytdl-1.0.0-arm64-v8a_armeabi-v7a-debug.apk`

### Step 3: Install on Connected Android Phone
```bash
adb install -r bin/ultimateytdl-1.0.0-arm64-v8a_armeabi-v7a-debug.apk
```

### Alternative: One-Click Cloud Build via GitHub Actions
Push this repository to GitHub and trigger the included workflow `.github/workflows/build-apk.yml` — it builds the debug APK on Ubuntu runners and uploads it as a downloadable artifact!
