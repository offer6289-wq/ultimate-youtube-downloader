[app]

# Title of your application
title = Ultimate YouTube Downloader

# Package name
package.name = ultimateytdl

# Package domain (needed for android/ios packaging)
package.domain = org.ultimateytdl

# Source code directory where main.py lives
source.dir = .

# Source files to include
source.include_exts = py,png,jpg,kv,atlas,xml,json

# Exclude tests, desktop caches, and CI artifacts from APK
source.exclude_dirs = tests,__pycache__,.pytest_cache,.git,.github,.venv,android,bin

# Application versioning
version = 1.0.0

# Application requirements
# yt-dlp is pure Python. FFmpeg is bundled as libffmpeg.so via jniLibs in CI
# (see .github/workflows/build-apk.yml & android/ANDROID_SETUP.md) so it runs
# cleanly from nativeLibraryDir on Android 10+ (W^X SELinux compliant).
requirements = python3,kivy==2.3.2,pyjnius,android,yt-dlp,pillow,requests,urllib3,certifi,idna,charset-normalizer,mutagen

# App icons / presplash
icon.filename = %(source.dir)s/assets/icon.png
presplash.filename = %(source.dir)s/assets/presplash.png

# Orientation: allow portrait and landscape seamlessly
orientation = all

# Fullscreen mode off so Android status bar and keyboard behave properly
fullscreen = 0

# Keep screen softly managed by Android
android.wakelock = False

[android]

# Permissions
# Android 10+ (API 29+) writes to /storage/emulated/0/Download/ via MediaStore.Downloads
# without needing WRITE_EXTERNAL_STORAGE. Legacy API <= 28 uses maxSdkVersion=28.
android.permissions = INTERNET,ACCESS_NETWORK_STATE,READ_MEDIA_VIDEO,READ_MEDIA_AUDIO,POST_NOTIFICATIONS,(name=android.permission.WRITE_EXTERNAL_STORAGE;maxSdkVersion=28),(name=android.permission.READ_EXTERNAL_STORAGE;maxSdkVersion=32)

# Target modern Android SDK while keeping Android 7.0+ compatibility
android.api = 34
android.minapi = 24
android.ndk_api = 24

# arm64-v8a covers modern 64-bit Android devices and keeps CI build time fast.
# Add armeabi-v7a if you also need legacy 32-bit device support.
android.archs = arm64-v8a

# Accept SDK licenses automatically in CI
android.accept_sdk_license = True

# Package native FFmpeg binaries staged by CI or android/setup_ffmpeg_android.sh
# android.add_libs_arm64_v8a = libs/arm64-v8a/*.so

# Required so Android extracts libffmpeg.so to nativeLibraryDir with execute permission (+x):
android.extra_manifest_application_arguments = android:extractNativeLibs="true" android:requestLegacyExternalStorage="true"

# AndroidX support (needed for FileProvider if opening file:// paths on legacy Android)
android.enable_androidx = True

# FileProvider XML resource paths (staged under android_res/xml/file_paths.xml)
android.add_resources = android_res

[buildozer]
log_level = 2
warn_on_root = 0
