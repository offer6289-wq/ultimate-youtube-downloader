# Required AndroidManifest Additions for Full Feature Support

When building with Buildozer (python-for-android) or Chaquopy, ensure these entries are present in `AndroidManifest.xml`:

## 1. `<application>` attributes (CRITICAL for FFmpeg on Android 10+)
```xml
android:extractNativeLibs="true"
android:requestLegacyExternalStorage="true"
```
Why: On Android 10+ (API 29+), SELinux enforces **W^X** — executing binaries copied into `/data/data/<pkg>/files/` is denied. Packaging FFmpeg as `libffmpeg.so` in `jniLibs/<abi>/` with `extractNativeLibs="true"` makes Android extract it to `applicationInfo.nativeLibraryDir` with executable (`+x`) permissions where `subprocess.Popen` works cleanly.

## 2. `FileProvider` (for opening legacy file paths safely without `FileUriExposedException`)
Place `android/file_paths.xml` into `android_res/xml/file_paths.xml` and add inside `<application>`:
```xml
<provider
    android:name="androidx.core.content.FileProvider"
    android:authorities="${applicationId}.fileprovider"
    android:exported="false"
    android:grantUriPermissions="true">
    <meta-data
        android:name="android.support.FILE_PROVIDER_PATHS"
        android:resource="@xml/file_paths" />
</provider>
```
Note: Files saved on Android 10+ via `MediaStore.Downloads` already return a `content://media/external/downloads/...` URI, so `Intent.ACTION_VIEW` works immediately even without `FileProvider`.

## 3. `<queries>` (Android 11+ Package Visibility)
To ensure `Intent.ACTION_VIEW` can launch external video/audio players cleanly on Android 11+:
```xml
<queries>
    <intent>
        <action android:name="android.intent.action.VIEW" />
        <data android:mimeType="video/*" />
    </intent>
    <intent>
        <action android:name="android.intent.action.VIEW" />
        <data android:mimeType="audio/*" />
    </intent>
</queries>
```
