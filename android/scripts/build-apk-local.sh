#!/usr/bin/env bash
# build-apk.ps1 for Linux: builds and signs the Android app on this PC into
# dist/android, as Jenkins does. The key is ~/.d2n-android/release.jks (chmod 600);
# its password is in the desktop's keyring (libsecret), saved once with:
#   secret-tool store --label="D2N Android keystore" service d2n-android key keystore-password
# It is read for this run only, then build-apk.sh runs the Docker build.
set -euo pipefail

key="${D2N_KEY_DIR:-$HOME/.d2n-android}/release.jks"
if [ ! -f "$key" ]; then
  echo "build-apk-local: $key is missing (copy release.jks there, chmod 600)." >&2
  exit 2
fi
password="$(secret-tool lookup service d2n-android key keystore-password || true)"
if [ -z "$password" ]; then
  echo "build-apk-local: no password in the keyring; save it once with:" >&2
  echo "  secret-tool store --label=\"D2N Android keystore\" service d2n-android key keystore-password" >&2
  exit 2
fi

D2N_KEYSTORE_FILE="$key" D2N_KEYSTORE_PASSWORD="$password" exec bash "$(dirname "$0")/build-apk.sh"
