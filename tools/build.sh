#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

# Do not use the host's Java 26 with the pinned Gradle/AGP toolchain.
if [[ -z "${JAVA_HOME:-}" && -x /usr/lib/jvm/java-21-openjdk-amd64/bin/java ]]; then
    export JAVA_HOME=/usr/lib/jvm/java-21-openjdk-amd64
fi
if [[ -z "${ANDROID_HOME:-}" && -d "$HOME/Android/Sdk" ]]; then
    export ANDROID_HOME="$HOME/Android/Sdk"
fi
gecko_patch_mode="${ORG_GRADLE_PROJECT_geckoNetworkPatch:-patched}"
for build_arg in "$@"; do
    if [[ "$build_arg" == -PgeckoNetworkPatch=* ]]; then
        gecko_patch_mode="${build_arg#-PgeckoNetworkPatch=}"
    fi
done
if [[ "$gecko_patch_mode" != stock ]]; then
    python3 tools/prepare-gecko-network-patch.py
fi
exec ./gradlew --console=plain :framework-host:assembleDebug :engine-probe:assembleDebug :external-host:assembleDebug :external-host-b:assembleDebug "$@"

