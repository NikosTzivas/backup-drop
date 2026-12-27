#!/bin/bash
# Builds the APK with the Ubuntu packages: aapt apksigner zipalign dalvik-exchange android-sdk-platform-23
# Usage: ./build.sh /path/to/keystore.jks   (password in KS_PASS)
set -euo pipefail
cd "$(dirname "$0")"
JAR=/usr/lib/android-sdk/platforms/android-23/android.jar
rm -rf build && mkdir -p build/classes build/test
javac -encoding utf-8 -d build/test src/gr/tzivas/backupdrop/join/Parts.java test/PartsTest.java
java -cp build/test gr.tzivas.backupdrop.join.PartsTest
javac -encoding utf-8 -nowarn -source 8 -target 8 -bootclasspath "$JAR" -d build/classes src/gr/tzivas/backupdrop/join/*.java
dalvik-exchange --dex --output=build/classes.dex build/classes
aapt package -f -M AndroidManifest.xml -S res -I "$JAR" -F build/unaligned.apk
(cd build && aapt add unaligned.apk classes.dex >/dev/null)
zipalign -f 4 build/unaligned.apk build/aligned.apk
apksigner sign --ks "$1" --ks-pass env:KS_PASS --out build/BackupDrop-Join.apk build/aligned.apk
apksigner verify --min-sdk-version 24 build/BackupDrop-Join.apk
