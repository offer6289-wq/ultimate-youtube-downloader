#!/usr/bin/env bash
set -euo pipefail

# Helper script to stage prebuilt Android FFmpeg binaries as libffmpeg.so
# into libs/<abi>/libffmpeg.so so Buildozer packages them into nativeLibraryDir.
#
# WHY libffmpeg.so?
# On Android 10+ (API 29+), W^X SELinux rules block exec() from app data dirs.
# Placing the FFmpeg executable at jniLibs/<abi>/libffmpeg.so with
# android:extractNativeLibs="true" ensures Android installs it with +x in
# applicationInfo.nativeLibraryDir, which core/android_bridge.py detects automatically.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
LIBS_DIR="$PROJECT_ROOT/libs"

mkdir -p "$LIBS_DIR/arm64-v8a" "$LIBS_DIR/armeabi-v7a" "$PROJECT_ROOT/android_res/xml"
cp "$SCRIPT_DIR/file_paths.xml" "$PROJECT_ROOT/android_res/xml/file_paths.xml"

cat <<'EOF'
Directories prepared:
  libs/arm64-v8a/
  libs/armeabi-v7a/
  android_res/xml/file_paths.xml

To populate libffmpeg.so (choose ONE verified source):

Option A (Recommended — extract from youtubedl-android / ffmpeg-android release):
  1. Download the prebuilt libffmpeg.so (built with libmp3lame, libopus, aac, mp4, mkv, webm)
     for arm64-v8a (and optionally armeabi-v7a) from:
       https://github.com/yausername/ffmpeg  (or Termux / ffmpeg-kit / your own NDK build)
  2. Verify the binary is an ELF shared/PIE executable for AArch64:
       file libs/arm64-v8a/libffmpeg.so
  3. Place it at:
       libs/arm64-v8a/libffmpeg.so
       libs/armeabi-v7a/libffmpeg.so   (optional for 32-bit devices)

Option B (Build from source with Android NDK using python-for-android recipe):
  Add 'ffmpeg' to requirements in buildozer.spec (takes 20-40 min on first compile,
  and ensure --enable-libmp3lame --enable-libopus are enabled for MP3/OPUS conversion).

After placing libffmpeg.so, uncomment these lines in buildozer.spec:
  android.add_libs_arm64_v8a = libs/arm64-v8a/*.so
  android.add_libs_armeabi_v7a = libs/armeabi-v7a/*.so
  android.add_resources = android_res

Then build the APK:
  buildozer -v android debug
EOF
