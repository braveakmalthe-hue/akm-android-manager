# Project: AKM Android Dev Manager (Universal Linux AppImage)

## Core Goal
Build a cross-distro Linux desktop GUI application packaged as a standalone `x86_64` AppImage that automates setting up a lightweight Android development environment (VS Code + OpenJDK + Android Command-Line Tools + SDK Build Tools + Emulator + automatic `ANDROID_HOME` & `PATH` setup) without installing full Android Studio.

## Tech Stack & Compatibility Rules
- **Language & GUI**: Python 3 + `tkinter` (built-in standard library) with `ttk` modern styling, OR Go + Fyne. Prefer **Python 3 + `tkinter`** with **zero external third-party pip dependencies** (`urllib.request`, `json`, `subprocess`, `threading`, `re`, `os`, `shutil` only) so the AppImage has zero wheel/C-extension conflicts.
- **GLIBC Compatibility**: Ensure all scripts and AppImage packaging target Ubuntu 22.04 LTS (`GLIBC 2.35`) compatibility so the AppImage runs across Ubuntu, Ubuntu MATE, Linux Mint, Debian, Fedora, Arch, and openSUSE.
- **Privilege Elevation**: Never require running the entire AppImage as `root`. Use `pkexec` (with `sudo` terminal fallback) strictly for system package manager calls (`apt`, `dnf`, `pacman`, `zypper`), while installing the Android SDK and AVDs inside `$HOME/Android/Sdk`.
- **FUSE-less Support**: Document and ensure compatibility with `--appimage-extract-and-run` for containers or minimal systems lacking `libfuse2`.

## Required Application Architecture

### 1. `core/system_detect.py`
- Parse `/etc/os-release` (`ID`, `ID_LIKE`, `PRETTY_NAME`) and `uname -m`.
- Map distro families to native package managers (`apt`, `dnf`, `pacman`, `zypper`).
- Check installed status and versions of: OpenJDK (`java -version`), VS Code (`code --version`), Android `sdkmanager`, `adb`, `emulator`, KVM (`/dev/kvm` existence and user `kvm` group membership), and `ANDROID_HOME` in `PATH`.

### 2. `core/installer.py` (Install / Edit / Fix / Delete)
- **Install**:
  1. Install prerequisites (`curl`, `unzip`, `libglu1-mesa`/`mesa-libGLU`, OpenJDK 17/21) and VS Code via native repo/package.
  2. Dynamically fetch the latest `commandlinetools-linux-*_latest.zip` URL from Google's official repository (`https://google.com` or `https://android.com`).
  3. Extract strictly into `$HOME/Android/Sdk/cmdline-tools/latest/` (fixing nested `cmdline-tools/cmdline-tools` structure automatically).
  4. Auto-accept licenses (`yes | sdkmanager --licenses`) and install `platform-tools`, latest `platforms;android-*`, latest `build-tools;*`, `emulator`, and `system-images;android-35;google_apis;x86_64`.
  5. Create a default AVD (`akm_pixel_avd`) via `avdmanager`.
  6. Inject `ANDROID_HOME`, `JAVA_HOME`, and `PATH` exports inside a clearly delimited block (`# >>> AKM ANDROID MANAGER >>>` ... `# <<< AKM ANDROID MANAGER <<<`) in `~/.bashrc`, `~/.zshrc`, and `~/.profile` idempotently.
- **Edit**:
  - List installed vs. available SDK platforms, build-tools, and AVDs so the user can install/remove specific versions or create/delete AVDs.
- **Fix (Doctor Mode)**:
  - One-click repairs for: pending SDK licenses, broken `cmdline-tools/latest` folder path, missing `ANDROID_HOME`/`PATH` shell block, `/dev/kvm` permissions (`usermod -aG kvm $USER`), and stale AVD `.lock` files.
- **Delete (Clean Uninstall)**:
  - Safely remove `$HOME/Android/Sdk`, `~/.android`, strip only the `# >>> AKM ANDROID MANAGER >>>` block from shell profiles, and optionally uninstall VS Code/OpenJDK.

### 3. `core/akm_ai.py` (AKM AI Assistant - BYOK Groq)
- **Config Storage**: Store user's Groq API key (`gsk_...`) and selected model (`llama-3.3-70b-versatile` or `llama-3.1-8b-instant`) in `~/.config/akm-android-manager/config.json` with `0600` file permissions. Never print or log the API key.
- **Groq Integration**: Use Python `urllib.request` to call `https://groq.com`. Include a "Test Key" button.
- **Diagnostic Context**: When an error occurs or the user asks for help, automatically attach OS info, `ANDROID_HOME`/`JAVA_HOME`/`PATH`, `/dev/kvm` status, and the last 40 lines of terminal output.
- **Structured Output & Safety**: Instruct Groq to return JSON with `explanation` and `fix_command`. Display the suggested command in the UI and require the user to click **"Apply Fix"** before executing it.

### 4. `ui/main_window.py`
- Clean tabbed GUI with:
  1. **Dashboard**: Live status badges (OS, JDK, VS Code, SDK, Emulator, KVM, PATH) + Refresh button.
  2. **Install & Edit**: One-click Full Install + checkboxes for SDK versions, Build Tools, Emulator, and VS Code extensions.
  3. **Fix (Doctor)**: Diagnostic checks with individual and "Fix All" buttons.
  4. **AKM AI Assistant**: Groq BYOK settings bar + error analyzer chat + "Apply Fix" command runner.
  5. **Uninstall**: Granular cleanup checkboxes.
  6. **Live Terminal Output**: Non-blocking threaded subprocess streamer at the bottom of the window.

### 5. `build_appimage.sh`
- Script to bundle the project into an `AppDir` with `AppRun`, `.desktop` file, icon, and package it using `appimagetool-x86_64.AppImage` into `AKM-Android-Manager-x86_64.AppImage`.
