#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APK_PATH="${SCRIPT_DIR}/build/god-mode-director.apk"
PORT="4517"
PIN=""
INSTALL=0

while [ $# -gt 0 ]; do
  case "$1" in
    --install)
      INSTALL=1
      shift
      ;;
    --pin)
      PIN="${2:-}"
      shift 2
      ;;
    --port)
      PORT="${2:-4517}"
      shift 2
      ;;
    *)
      echo "Unknown argument: $1" >&2
      exit 1
      ;;
  esac
done

ADB_BIN="$(command -v adb || true)"
if [ -z "${ADB_BIN}" ]; then
  SDK_DIR="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-${HOME}/Library/Android/sdk}}"
  if [ -x "${SDK_DIR}/platform-tools/adb" ]; then
    ADB_BIN="${SDK_DIR}/platform-tools/adb"
  fi
fi

if [ -z "${ADB_BIN}" ] || [ ! -x "${ADB_BIN}" ]; then
  echo "ERROR: adb not found." >&2
  exit 1
fi

"${ADB_BIN}" reverse "tcp:${PORT}" "tcp:${PORT}"

if [ "${INSTALL}" -eq 1 ]; then
  if [ ! -f "${APK_PATH}" ]; then
    echo "APK not found at ${APK_PATH}. Run build_apk.sh first." >&2
    exit 1
  fi
  "${ADB_BIN}" install -r "${APK_PATH}"
fi

if [ -n "${PIN}" ]; then
  "${ADB_BIN}" shell am start -n "io.godmode.director/.MainActivity" --es pair_pin "${PIN}"
else
  "${ADB_BIN}" shell am start -n "io.godmode.director/.MainActivity"
fi
