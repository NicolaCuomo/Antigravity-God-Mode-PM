#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BUILD_DIR="${SCRIPT_DIR}/build"
OBJ_DIR="${BUILD_DIR}/obj"
GEN_DIR="${BUILD_DIR}/gen"
CLASSES_DIR="${BUILD_DIR}/classes"
DEX_DIR="${BUILD_DIR}/dex"
APK_UNALIGNED="${BUILD_DIR}/god-mode-director.unaligned.apk"
APK_ALIGNED="${BUILD_DIR}/god-mode-director.aligned.apk"
APK_OUT="${BUILD_DIR}/god-mode-director.apk"
KEYSTORE="${GOD_MODE_ANDROID_KEYSTORE:-/tmp/godmode_android_debug.keystore}"

# Auto-detect JAVA_HOME
if [ -z "${JAVA_HOME:-}" ] || [ ! -x "${JAVA_HOME}/bin/javac" ]; then
  for cand in \
    "/Applications/Android Studio.app/Contents/jbr/Contents/Home" \
    "/opt/homebrew/opt/openjdk/libexec/openjdk.jdk/Contents/Home" \
    "/opt/homebrew/opt/openjdk" \
    "/usr/lib/jvm/default-java"; do
    if [ -x "${cand}/bin/javac" ]; then
      export JAVA_HOME="${cand}"
      break
    fi
  done
  if [ -z "${JAVA_HOME:-}" ] && [ -x /usr/libexec/java_home ]; then
    export JAVA_HOME="$(/usr/libexec/java_home 2>/dev/null || true)"
  fi
fi

if [ -z "${JAVA_HOME:-}" ] || [ ! -x "${JAVA_HOME}/bin/javac" ]; then
  echo "ERROR: JAVA_HOME with javac/keytool not found." >&2
  exit 1
fi
export PATH="${JAVA_HOME}/bin:${PATH}"

# Auto-detect Android SDK
SDK_DIR="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}"
if [ -z "${SDK_DIR}" ] || [ ! -d "${SDK_DIR}" ]; then
  for cand in "${HOME}/Library/Android/sdk" "${HOME}/Android/Sdk"; do
    if [ -d "${cand}" ]; then
      SDK_DIR="${cand}"
      break
    fi
  done
fi

if [ -z "${SDK_DIR}" ] || [ ! -d "${SDK_DIR}" ]; then
  echo "ERROR: Android SDK not found. Set ANDROID_HOME or ANDROID_SDK_ROOT." >&2
  exit 1
fi

BUILD_TOOLS_DIR="$(ls -d "${SDK_DIR}/build-tools/"* 2>/dev/null | sort -V | tail -n 1 || true)"
if [ -z "${BUILD_TOOLS_DIR}" ] || [ ! -x "${BUILD_TOOLS_DIR}/aapt2" ]; then
  echo "ERROR: Android SDK build-tools (aapt2/zipalign/apksigner) not found under ${SDK_DIR}/build-tools." >&2
  exit 1
fi

PLATFORM_JAR=""
for api in 34 35 36 33; do
  if [ -f "${SDK_DIR}/platforms/android-${api}/android.jar" ]; then
    PLATFORM_JAR="${SDK_DIR}/platforms/android-${api}/android.jar"
    break
  fi
done
if [ -z "${PLATFORM_JAR}" ]; then
  PLATFORM_JAR="$(ls "${SDK_DIR}/platforms/"*/android.jar 2>/dev/null | sort -V | tail -n 1 || true)"
fi
if [ -z "${PLATFORM_JAR}" ] || [ ! -f "${PLATFORM_JAR}" ]; then
  echo "ERROR: android.jar not found under ${SDK_DIR}/platforms." >&2
  exit 1
fi

AAPT2="${BUILD_TOOLS_DIR}/aapt2"
ZIPALIGN="${BUILD_TOOLS_DIR}/zipalign"
APKSIGNER="${BUILD_TOOLS_DIR}/apksigner"
D8="${BUILD_TOOLS_DIR}/d8"
if [ ! -x "${D8}" ]; then
  D8="$(command -v d8 || true)"
fi
if [ -z "${D8}" ] || [ ! -x "${D8}" ]; then
  echo "ERROR: d8 compiler not found." >&2
  exit 1
fi

rm -rf "${BUILD_DIR}"
mkdir -p "${OBJ_DIR}" "${GEN_DIR}" "${CLASSES_DIR}" "${DEX_DIR}"

"${AAPT2}" compile --dir "${SCRIPT_DIR}/res" -o "${OBJ_DIR}/res.zip"
"${AAPT2}" link \
  -o "${APK_UNALIGNED}" \
  -I "${PLATFORM_JAR}" \
  --manifest "${SCRIPT_DIR}/AndroidManifest.xml" \
  --java "${GEN_DIR}" \
  "${OBJ_DIR}/res.zip"

JAVA_SRCS=()
while IFS= read -r f; do
  JAVA_SRCS+=("${f}")
done < <(find "${SCRIPT_DIR}/src" "${GEN_DIR}" -name '*.java')

javac --release 11 -classpath "${PLATFORM_JAR}" -d "${CLASSES_DIR}" "${JAVA_SRCS[@]}"

CLASS_FILES=()
while IFS= read -r c; do
  CLASS_FILES+=("${c}")
done < <(find "${CLASSES_DIR}" -name '*.class')

"${D8}" --min-api 26 --lib "${PLATFORM_JAR}" --output "${DEX_DIR}" "${CLASS_FILES[@]}"

(
  cd "${DEX_DIR}"
  zip -q -j "${APK_UNALIGNED}" classes.dex
)

"${ZIPALIGN}" -f -p 4 "${APK_UNALIGNED}" "${APK_ALIGNED}"

if [ ! -f "${KEYSTORE}" ]; then
  keytool -genkeypair -v \
    -keystore "${KEYSTORE}" \
    -storepass android \
    -alias androiddebugkey \
    -keypass android \
    -keyalg RSA \
    -keysize 2048 \
    -validity 10000 \
    -dname "CN=GodModeDebug,O=GodMode,C=US" >/dev/null 2>&1
fi

"${APKSIGNER}" sign \
  --ks "${KEYSTORE}" \
  --ks-pass pass:android \
  --key-pass pass:android \
  --ks-key-alias androiddebugkey \
  --out "${APK_OUT}" \
  "${APK_ALIGNED}"

"${APKSIGNER}" verify --verbose "${APK_OUT}"
ls -lh "${APK_OUT}"
