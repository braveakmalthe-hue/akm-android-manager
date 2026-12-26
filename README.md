# AKM Android Dev Manager

A lightweight Linux desktop app that sets up an Android development environment without full Android Studio.

It installs VS Code, OpenJDK, the Android Command-Line Tools, SDK packages, and an emulator. It also creates a default virtual device (AVD) and sets `ANDROID_HOME`, `JAVA_HOME`, and `PATH` in your shell profiles.

It is a Python 3 + `tkinter` app with no third-party pip packages. It ships as one portable `x86_64` AppImage.

---

## Features

- **One-click Full Install**: prerequisites, OpenJDK 17, VS Code, Android Command-Line Tools, latest platform and build-tools, emulator, Android 35 system image, default AVD `akm_pixel_avd`, and shell profile setup.
- **Edit**: list installed and available SDK packages, install or remove specific versions, and create or delete AVDs.
- **Doctor (Fix)**: checks SDK licenses, `cmdline-tools/latest` layout, shell profile block, KVM permissions, stale AVD lock files, and Java. Each check has its own fix, plus a "Fix All" button.
- **AKM AI Assistant (BYOK Groq)**: add your own Groq API key, test it, and ask about errors. The app attaches system diagnostics and the last 40 terminal lines. The AI returns an explanation and one suggested command. It runs only after you click **Apply Fix**.
- **Clean Uninstall**: remove the SDK, `~/.android`, the shell profile block, and optionally VS Code and OpenJDK.
- **Live terminal**: all long tasks run in background threads, and their output streams into the bottom panel.

## Supported distributions

The app detects the distribution from `/etc/os-release` and picks the native package manager:

| Family | Package manager | Examples |
|---|---|---|
| Debian/Ubuntu | `apt` | Ubuntu, Ubuntu MATE, Linux Mint, Debian, Pop!_OS, Zorin |
| Fedora/RHEL | `dnf` | Fedora, RHEL, Rocky Linux, AlmaLinux |
| Arch | `pacman` | Arch, Manjaro, EndeavourOS, Garuda |
| SUSE | `zypper` | openSUSE Leap, openSUSE Tumbleweed, SLES |

The AppImage uses the system `python3` and `tkinter` at runtime, so it has no bundled GLIBC libraries. It runs on Ubuntu 22.04 (GLIBC 2.35) and newer distributions.

## Requirements

**To run the AppImage**

- Linux `x86_64`
- `python3` with `tkinter` (package name `python3-tk` on Debian/Ubuntu and openSUSE, `python3-tkinter` on Fedora, `tk` on Arch)
- `pkexec` or `sudo` for system package installs. The app never requires running as root.
- `bash` for the Apply Fix command runner
- FUSE (`libfuse2`) for the normal AppImage launch, or use `--appimage-extract-and-run` when FUSE is missing

**To build the AppImage**

- Linux `x86_64`
- `bash`, `curl` or `wget` (to download `appimagetool`)
- `python3` (to generate the icon if it is missing)
- Run as a normal user. Do not run the build as root.

## Build

```bash
./build_appimage.sh
```

The script:

1. Creates `build/akm-android-manager.AppDir` with `AppRun`, `.desktop` entry, icon, and the Python source under `usr/share/akm-android-manager/`.
2. Downloads `appimagetool-x86_64.AppImage` into `build/tools/` (cached after the first time).
3. Packages the output as `AKM-Android-Manager-x86_64.AppImage` in the project root.
4. Uses `--appimage-extract-and-run` automatically when FUSE is not available.

## Run

Normal launch:

```bash
./AKM-Android-Manager-x86_64.AppImage
```

FUSE-less launch (containers, minimal systems, or missing `libfuse2`):

```bash
./AKM-Android-Manager-x86_64.AppImage --appimage-extract-and-run
```

Run from source (for development):

```bash
python3 main.py
```

No installation is needed. The Android SDK goes to `$HOME/Android/Sdk`, and user data goes to `$HOME/.android`.

## How to use

1. **Dashboard**: see live status for OS, OpenJDK, VS Code, Android SDK, Emulator, KVM, and `ANDROID_HOME`/`PATH`. Click **Refresh** to re-check.
2. **Install & Edit**: tick the options you want and click **Full Install**. Use **Refresh List** to load SDK packages, then install or remove selected packages. Use the AVD section to create or delete virtual devices.
3. **Fix (Doctor)**: click **Refresh Checks**, then fix single items or click **Fix All**.
4. **AKM AI Assistant**: paste your Groq API key (it starts with `gsk_`), pick a model, click **Save Settings**, then **Test Key**. Ask a question or click **Analyze Last Error**. Review the suggested command, then click **Apply Fix** to run it.
5. **Uninstall**: select what to remove and confirm.

## AKM AI Assistant (Groq BYOK)

- Get a free API key from `https://console.groq.com`.
- The key is saved in `~/.config/akm-android-manager/config.json` with file mode `0600` in a `0700` folder.
- The app never prints or logs the key. The UI shows a masked form.
- Supported models: `llama-3.3-70b-versatile` and `llama-3.1-8b-instant`.
- The app sends your question, system diagnostics, and the last 40 terminal lines to Groq at `https://api.groq.com`.
- The AI replies with JSON: `explanation` and `fix_command`. The command is only a suggestion. It runs only when you click **Apply Fix**.
- Without a key, everything else in the app still works.

## Shell profile changes

The app adds one block to `~/.bashrc`, `~/.zshrc`, and `~/.profile`:

```bash
# >>> AKM ANDROID MANAGER >>>
export ANDROID_HOME="$HOME/Android/Sdk"
export ANDROID_SDK_ROOT="$ANDROID_HOME"
export JAVA_HOME="..."
export PATH="$JAVA_HOME/bin:$PATH"
export PATH="$ANDROID_HOME/cmdline-tools/latest/bin:$ANDROID_HOME/platform-tools:$ANDROID_HOME/emulator:$PATH"
# <<< AKM ANDROID MANAGER <<<
```

- Adding it again replaces the old block. It never makes duplicates.
- Uninstall removes only this block.
- Open a new terminal after the block is added.

## Command-line tools download

The app asks Google's official repository (`repository2-3.xml`, then `repository2-1.xml`) for the newest `commandlinetools-linux-*_latest.zip` URL. If that fails, it reads the official download page. If that also fails, it uses a built-in fallback URL. It always extracts the tools to:

```text
$HOME/Android/Sdk/cmdline-tools/latest/
```

Nested folders such as `cmdline-tools/cmdline-tools/` are fixed automatically.

## Uninstall

Use the **Uninstall** tab. It can remove:

- `$HOME/Android/Sdk`
- `$HOME/.android` (AVDs, emulator data, adb keys)
- the AKM block from your shell profiles
- the VS Code system package (optional)
- the OpenJDK system package (optional)

Paths are checked before removal. The app refuses to delete `/` or your home folder.

## Project structure

```text
.
├── main.py                     # Entry point
├── core/
│   ├── system_detect.py        # Distro, package manager, tool and KVM checks
│   ├── installer.py            # Install, Edit, Doctor fixes, Uninstall
│   └── akm_ai.py               # Groq BYOK config, key test, diagnostics, analysis
├── ui/
│   └── main_window.py          # Tabbed tkinter GUI and live terminal panel
├── assets/
│   ├── make_icon.py            # Icon generator (standard library only)
│   └── akm.png                 # 256x256 app icon
├── build_appimage.sh           # AppImage builder
├── AGENTS.md                   # Project architecture notes
└── README.md
```

## Troubleshooting

- **"Python 3 tkinter is not installed"**: install `python3-tk` (Debian/Ubuntu, openSUSE), `python3-tkinter` (Fedora), or `tk` (Arch), then run again.
- **AppImage will not start, or FUSE is missing**: run `./AKM-Android-Manager-x86_64.AppImage --appimage-extract-and-run`.
- **"sdkmanager not found"**: open **Install & Edit** and run **Full Install**, or use **Fix (Doctor)** to repair the `cmdline-tools/latest` layout.
- **Emulator says KVM is not available**: enable VT-x or AMD-V in BIOS. Then use **Fix (Doctor)** to add your user to the `kvm` group and log out and back in.
- **A package prompt is dismissed or fails**: system installs need `pkexec` or `sudo`. Make sure one is installed and you can approve the password prompt.
- **The terminal does not show new environment variables**: the shell block affects new terminals only. Open a new terminal window.

## Notes

- The app installs the Android SDK per user in `$HOME/Android/Sdk`. It does not install full Android Studio.
- System package manager calls (`apt`, `dnf`, `pacman`, `zypper`) use `pkexec` with a `sudo` fallback.
- The AppImage bundles only scripts and the icon. It does not bundle Python or tkinter.
- The app uses Python 3 standard library modules only. There are no pip dependencies.
