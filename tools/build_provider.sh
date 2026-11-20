#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ -z "${JAVA_HOME:-}" && -x /usr/lib/jvm/java-21-openjdk-amd64/bin/java ]]; then
    export JAVA_HOME=/usr/lib/jvm/java-21-openjdk-amd64
fi
if [[ -z "${ANDROID_HOME:-}" && -d "$HOME/Android/Sdk" ]]; then
    export ANDROID_HOME="$HOME/Android/Sdk"
fi
api33_jar="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}/platforms/android-33/android.jar"
if [[ ! -f "$api33_jar" ]]; then
    api33_jar="$PWD/.tools/platform-api-sdk/platforms/android-33/android.jar"
fi
if [[ ! -f "$api33_jar" ]]; then
    echo 'Install the API33 public SDK platform before building the device-pinned provider adapter.' >&2
    exit 1
fi
python3 tools/prepare-gecko-network-patch.py
python3 tools/generate_platform_stubs.py --android-jar "$api33_jar"
./gradlew --console=plain :provider-app:assembleDebug :provider-loader-host:assembleDebug :framework-host:assembleDebug "$@"
mkdir -p provider-app/build/reports
python3 tools/verify_provider_apk.py provider-app/build/outputs/apk/debug/provider-app-debug.apk \
    --report provider-app/build/reports/provider-apk-verification.json
