#!/usr/bin/env bash
# Build AKM-Android-Manager-x86_64.AppImage
#
# The AppImage bundles only Python source files, a desktop entry, an icon and
# the AppRun launcher. No native binaries are bundled, so the AppImage runs on
# Ubuntu 22.04 (GLIBC 2.35) and on newer distros (Debian, Fedora, Arch, openSUSE).
# It uses the system python3 + tkinter at runtime.
#
# FUSE-less use (containers / minimal systems without libfuse2):
#   ./AKM-Android-Manager-x86_64.AppImage --appimage-extract-and-run
# The build script also uses that flag automatically when FUSE is unavailable.

set -euo pipefail

APP_NAME="AKM Android Dev Manager"
APP_ID="akm-android-manager"
APP_EXEC="akm-android-manager"
OUTPUT_NAME="AKM-Android-Manager-x86_64.AppImage"
ARCH="x86_64"

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BUILD_DIR="${ROOT_DIR}/build"
APPDIR="${BUILD_DIR}/${APP_ID}.AppDir"
TOOLS_DIR="${BUILD_DIR}/tools"
APPIMAGETOOL="${TOOLS_DIR}/appimagetool-x86_64.AppImage"
APPIMAGETOOL_URL="https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage"
OUTPUT_PATH="${ROOT_DIR}/${OUTPUT_NAME}"

say() { printf '[build] %s\n' "$*"; }
die() { printf '[build] ERROR: %s\n' "$*" >&2; exit 1; }

# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------
[ "$(uname -s)" = "Linux" ] || die "This build script only runs on Linux."
MACHINE="$(uname -m)"
if [ "$MACHINE" != "x86_64" ]; then
    die "Target is x86_64, but this machine is ${MACHINE}. Build on an x86_64 host."
fi

for required in main.py core/system_detect.py core/installer.py core/akm_ai.py ui/main_window.py; do
    [ -f "${ROOT_DIR}/${required}" ] || die "Missing project file: ${required}"
done

if [ ! -f "${ROOT_DIR}/assets/akm.png" ]; then
    say "Icon missing; generating assets/akm.png ..."
    command -v python3 >/dev/null 2>&1 || die "python3 is required to generate the icon."
    python3 "${ROOT_DIR}/assets/make_icon.py" "${ROOT_DIR}/assets/akm.png"
fi

if [ -r /etc/os-release ]; then
    GLIBC_VER="$(ldd --version 2>/dev/null | head -n1 | grep -oE '[0-9]+\.[0-9]+$' || true)"
    if [ -n "${GLIBC_VER}" ]; then
        say "Build host glibc: ${GLIBC_VER} (no host binaries are bundled; target is GLIBC 2.35+)."
    fi
fi

# ---------------------------------------------------------------------------
# AppDir skeleton
# ---------------------------------------------------------------------------
say "Preparing AppDir: ${APPDIR}"
rm -rf "${APPDIR}"
mkdir -p \
    "${APPDIR}/usr/share/akm-android-manager" \
    "${APPDIR}/usr/share/applications" \
    "${APPDIR}/usr/share/icons/hicolor/256x256/apps"

# Copy Python source (no compiled files, no caches)
cp "${ROOT_DIR}/main.py" "${APPDIR}/usr/share/akm-android-manager/"
cp -r "${ROOT_DIR}/core" "${ROOT_DIR}/ui" "${APPDIR}/usr/share/akm-android-manager/"
find "${APPDIR}" -type d -name '__pycache__' -prune -exec rm -rf {} +
find "${APPDIR}" -type f -name '*.pyc' -delete

# Icon (root + hicolor tree; filename must match Icon= in the .desktop file)
cp "${ROOT_DIR}/assets/akm.png" "${APPDIR}/${APP_ID}.png"
cp "${ROOT_DIR}/assets/akm.png" "${APPDIR}/usr/share/icons/hicolor/256x256/apps/${APP_ID}.png"

# Desktop entry (root + applications tree)
write_desktop_file() {
    cat > "$1" <<EOF
[Desktop Entry]
Type=Application
Name=${APP_NAME}
Comment=Set up a lightweight Android development environment on Linux
Exec=${APP_EXEC}
Icon=${APP_ID}
Terminal=false
Categories=Development;
Keywords=Android;SDK;Java;VS Code;Emulator;ADB;
StartupNotify=true
EOF
}
write_desktop_file "${APPDIR}/${APP_ID}.desktop"
write_desktop_file "${APPDIR}/usr/share/applications/${APP_ID}.desktop"

# AppRun launcher
cat > "${APPDIR}/AppRun" <<'EOF'
#!/bin/sh
# AppRun for AKM Android Dev Manager.
# Runs the bundled Python source with the system python3 + tkinter.
set -u

HERE="$(dirname "$(readlink -f "$0")")"
APP_DIR="${HERE}/usr/share/akm-android-manager"
export AKM_APP_DIR="${APP_DIR}"
export PYTHONDONTWRITEBYTECODE=1

show_error() {
    msg="$1"
    if command -v zenity >/dev/null 2>&1; then
        zenity --error --title="AKM Android Dev Manager" --text="$msg" >/dev/null 2>&1 || true
    elif command -v kdialog >/dev/null 2>&1; then
        kdialog --error "$msg" --title "AKM Android Dev Manager" >/dev/null 2>&1 || true
    elif command -v xmessage >/dev/null 2>&1; then
        xmessage -center "$msg" >/dev/null 2>&1 || true
    fi
    printf '%s\n' "$msg" >&2
}

PYTHON="${AKM_PYTHON:-}"
if [ -z "${PYTHON}" ]; then
    for candidate in python3 /usr/bin/python3 /usr/local/bin/python3; do
        if command -v "${candidate}" >/dev/null 2>&1; then
            PYTHON="$(command -v "${candidate}")"
            break
        fi
    done
fi

if [ -z "${PYTHON}" ]; then
    show_error "Python 3 was not found. Install it with your package manager (for example: sudo apt install python3 python3-tk)."
    exit 1
fi

if ! "${PYTHON}" -c 'import tkinter' >/dev/null 2>&1; then
    show_error "Python 3 tkinter is not installed. Install it with your package manager:
Debian/Ubuntu: sudo apt install python3-tk
Fedora: sudo dnf install python3-tkinter
Arch: sudo pacman -S tk
openSUSE: sudo zypper install python3-tk"
    exit 1
fi

exec "${PYTHON}" "${APP_DIR}/main.py" "$@"
EOF
chmod +x "${APPDIR}/AppRun"

# AppRun is a script, so the AppDir contains no host-compiled binaries.
if find "${APPDIR}" -type f \( -name '*.so' -o -name '*.so.*' \) | grep -q .; then
    die "Native libraries were found in AppDir; this breaks GLIBC portability."
fi

# ---------------------------------------------------------------------------
# Download appimagetool (cached in build/tools)
# ---------------------------------------------------------------------------
mkdir -p "${TOOLS_DIR}"
if [ ! -s "${APPIMAGETOOL}" ]; then
    say "Downloading appimagetool from ${APPIMAGETOOL_URL}"
    if command -v curl >/dev/null 2>&1; then
        curl -fL --retry 3 -o "${APPIMAGETOOL}.part" "${APPIMAGETOOL_URL}"
    elif command -v wget >/dev/null 2>&1; then
        wget -O "${APPIMAGETOOL}.part" "${APPIMAGETOOL_URL}"
    else
        die "curl or wget is required to download appimagetool."
    fi
    mv "${APPIMAGETOOL}.part" "${APPIMAGETOOL}"
    chmod +x "${APPIMAGETOOL}"
else
    say "Using cached appimagetool: ${APPIMAGETOOL}"
fi

# FUSE check: /dev/fuse + fusermount + kernel fuse support
have_fuse() {
    [ -e /dev/fuse ] || return 1
    if command -v fusermount >/dev/null 2>&1 || command -v fusermount3 >/dev/null 2>&1; then
        if [ -r /proc/filesystems ] && ! grep -q fuse /proc/filesystems 2>/dev/null; then
            return 1
        fi
        return 0
    fi
    return 1
}

# ---------------------------------------------------------------------------
# Package the AppImage
# ---------------------------------------------------------------------------
rm -f "${OUTPUT_PATH}"
say "Packaging ${OUTPUT_NAME} ..."
EXPORT_ARGS=("--no-appstream" "${APPDIR}" "${OUTPUT_PATH}")

if have_fuse; then
    if ARCH="${ARCH}" "${APPIMAGETOOL}" "${EXPORT_ARGS[@]}"; then
        say "appimagetool ran directly."
    else
        say "Direct appimagetool run failed; retrying with --appimage-extract-and-run ..."
        ARCH="${ARCH}" "${APPIMAGETOOL}" --appimage-extract-and-run "${EXPORT_ARGS[@]}"
    fi
else
    say "FUSE not available; running appimagetool with --appimage-extract-and-run ..."
    ARCH="${ARCH}" "${APPIMAGETOOL}" --appimage-extract-and-run "${EXPORT_ARGS[@]}"
fi

[ -s "${OUTPUT_PATH}" ] || die "AppImage was not created: ${OUTPUT_PATH}"
chmod +x "${OUTPUT_PATH}"

say "Done: ${OUTPUT_PATH} ($(du -h "${OUTPUT_PATH}" | cut -f1))"
say "Run:              ./${OUTPUT_NAME}"
say "FUSE-less run:    ./${OUTPUT_NAME} --appimage-extract-and-run"
say "Runtime needs:    system python3 + python3-tk (tkinter). pkexec or sudo is used only for package installs."
say "Test GLIBC note:  the AppImage carries scripts only, so no host glibc libraries are shipped."
