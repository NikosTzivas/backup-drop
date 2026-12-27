# Backup Drop Join (Android)

A one screen companion for tablets and phones: choose the downloaded parts (`.001`, `.002`, ...), check that none is
missing, join them into one file and optionally compare its `sha256`. It asks for no permissions and has no internet
access. Android 7.0 or newer.

The APK is published on the [Releases](https://github.com/NikosTzivas/backup-drop/releases) page when available.

## Build (Ubuntu)

```sh
sudo apt-get install default-jdk aapt apksigner zipalign dalvik-exchange android-sdk-platform-23
keytool -genkeypair -keystore ~/backup-drop.jks -alias bd -keyalg RSA -keysize 3072 -validity 10000
KS_PASS=your-keystore-password ./build.sh ~/backup-drop.jks
```

The APK is written to `build/BackupDrop-Join.apk`. Keep the keystore outside the repository: an update installs over
the old app only when it is signed with the same key.

The join rules live in `src/.../Parts.java`, without Android classes, and are tested by `test/PartsTest.java`.
