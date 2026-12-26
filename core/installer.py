"""Install / Edit / Fix / Delete backend for AKM Android Dev Manager.

Standard library only. All subprocess output is streamed line by line to a
callback so the GUI can show it live. System package manager calls are
elevated with pkexec (sudo fallback); the Android SDK is installed per-user
inside $HOME/Android/Sdk.
"""
from __future__ import annotations

import getpass
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

try:
    from . import system_detect as sd
except ImportError:  # pragma: no cover - allows direct script use
    import system_detect as sd


class InstallerError(Exception):
    """Raised when an install / fix / delete step fails."""


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DEFAULT_AVD_NAME = "akm_pixel_avd"
DEFAULT_SYSTEM_IMAGE = "system-images;android-35;google_apis;x86_64"
DEFAULT_AVD_DEVICE = "pixel_7"
USER_AGENT = "AKM-Android-Manager/1.0 (Linux)"

CMDLINE_TOOLS_REPO_URLS = [
    "https://dl.google.com/android/repository/repository2-3.xml",
    "https://dl.google.com/android/repository/repository2-1.xml",
]
CMDLINE_TOOLS_PAGE_URL = "https://developer.android.com/studio#command-line-tools-only"
CMDLINE_TOOLS_DOWNLOAD_BASE = "https://dl.google.com/android/repository/"
FALLBACK_CMDLINE_TOOLS_VERSION = "13114758"
CMDLINE_TOOLS_URL_RE = re.compile(r"commandlinetools-linux-(\d+)_latest\.zip")

DEFAULT_VSCODE_EXTENSIONS = [
    "ms-python.python",
]

PACKAGE_SPECS = {
    "apt": {
        "update": ["apt-get", "update"],
        "install": ["apt-get", "install", "-y"],
        "remove": ["apt-get", "remove", "-y"],
        "prereqs": ["curl", "unzip", "libglu1-mesa", "openjdk-17-jdk-headless"],
        "jdk": ["openjdk-17-jdk-headless"],
        "vscode": ["code"],
    },
    "dnf": {
        "update": ["dnf", "makecache"],
        "install": ["dnf", "install", "-y"],
        "remove": ["dnf", "remove", "-y"],
        "prereqs": ["curl", "unzip", "mesa-libGLU", "java-17-openjdk-devel"],
        "jdk": ["java-17-openjdk-devel"],
        "vscode": ["code"],
    },
    "pacman": {
        "update": ["pacman", "-Sy", "--noconfirm"],
        "install": ["pacman", "-S", "--noconfirm", "--needed"],
        "remove": ["pacman", "-R", "--noconfirm"],
        "prereqs": ["curl", "unzip", "glu", "jdk17-openjdk"],
        "jdk": ["jdk17-openjdk"],
        "vscode": ["code"],
    },
    "zypper": {
        "update": ["zypper", "--non-interactive", "refresh"],
        "install": ["zypper", "--non-interactive", "install"],
        "remove": ["zypper", "--non-interactive", "remove"],
        "prereqs": ["curl", "unzip", "libGLU1", "java-17-openjdk-devel"],
        "jdk": ["java-17-openjdk-devel"],
        "vscode": ["code"],
    },
}


# ---------------------------------------------------------------------------
# Output / subprocess streaming
# ---------------------------------------------------------------------------

def _emit(on_output, message):
    """Send one line of text to the output callback (never raises)."""
    if on_output is None:
        return
    try:
        on_output(str(message))
    except Exception:
        pass


def run_streamed(cmd, on_output=None, cwd=None, env=None, input_data=None, shell=False):
    """Run a command and stream merged stdout/stderr line by line.

    Returns {'returncode': int, 'output': str}. Each line (without the
    trailing newline) is passed to on_output as soon as it arrives.
    """
    if isinstance(cmd, str) and not shell:
        cmd = shlex.split(cmd)
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=cwd,
            env=env,
            shell=shell,
            stdin=subprocess.PIPE if input_data is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            errors="replace",
        )
    except OSError as exc:
        message = "Failed to start command: %s (%s)" % (cmd, exc)
        _emit(on_output, message)
        return {"returncode": 127, "output": message}

    lines = []
    try:
        if input_data is not None:
            try:
                proc.stdin.write(input_data)
                proc.stdin.flush()
            finally:
                proc.stdin.close()
        assert proc.stdout is not None
        for raw in proc.stdout:
            line = raw.rstrip("\r\n")
            lines.append(line)
            _emit(on_output, line)
        proc.wait()
    except Exception as exc:  # keep UI alive on read errors
        lines.append(str(exc))
        _emit(on_output, str(exc))
        try:
            proc.kill()
        except OSError:
            pass
        proc.wait()
    finally:
        try:
            if proc.stdout:
                proc.stdout.close()
        except OSError:
            pass
    return {"returncode": proc.returncode, "output": "\n".join(lines)}


def _tail(text, count=8):
    parts = [line for line in (text or "").strip().splitlines() if line.strip()]
    return "\n".join(parts[-count:])


def _require_ok(result, action):
    if result["returncode"] != 0:
        detail = _tail(result.get("output", ""))
        message = "%s failed (exit %s)." % (action, result["returncode"])
        if detail:
            message += "\n" + detail
        raise InstallerError(message)


def run_as_root(cmd, on_output=None, input_data=None):
    """Run a command as root with pkexec, falling back to sudo."""
    cmd = list(cmd)
    if os.geteuid() == 0:
        return run_streamed(cmd, on_output=on_output, input_data=input_data)
    if shutil.which("pkexec"):
        result = run_streamed(["pkexec"] + cmd, on_output=on_output)
        if result["returncode"] not in (126, 127):
            return result
        _emit(on_output, "[akm] pkexec failed; trying sudo fallback...")
    if shutil.which("sudo"):
        return run_streamed(["sudo"] + cmd, on_output=on_output, input_data=input_data)
    raise InstallerError("Root privileges are required, but pkexec and sudo were not found.")


def sdk_env(sdk_root=None):
    """Build the environment dict for SDK tools."""
    env = os.environ.copy()
    home = sdk_root or sd.get_android_home()
    java_home = sd.get_java_home()
    env["ANDROID_HOME"] = home
    env["ANDROID_SDK_ROOT"] = home
    if java_home:
        env["JAVA_HOME"] = java_home
    extra = [
        os.path.join(home, "cmdline-tools", "latest", "bin"),
        os.path.join(home, "platform-tools"),
        os.path.join(home, "emulator"),
    ]
    if java_home:
        extra.append(os.path.join(java_home, "bin"))
    current = env.get("PATH", "")
    env["PATH"] = os.pathsep.join(extra + ([current] if current else []))
    return env


def _chmod_bin(directory):
    if not os.path.isdir(directory):
        return
    for name in os.listdir(directory):
        path = os.path.join(directory, name)
        if os.path.isfile(path):
            try:
                os.chmod(path, os.stat(path).st_mode | 0o111)
            except OSError:
                pass


def _safe_rmtree(path):
    """Remove a tree, fixing read-only files/dirs if needed."""
    if not os.path.lexists(path):
        return

    def _handle(func, target, _exc):
        try:
            os.chmod(target, 0o700)
            func(target)
        except OSError:
            pass

    try:
        shutil.rmtree(path, onexc=_handle)
    except TypeError:  # Python < 3.12
        shutil.rmtree(path, onerror=_handle)


def _manager_spec():
    os_info = sd.get_os_info()
    manager = os_info.get("package_manager")
    if manager not in PACKAGE_SPECS:
        raise InstallerError(
            "Unsupported distribution: %s. Supported package managers: apt, dnf, pacman, zypper."
            % os_info.get("pretty_name", "unknown")
        )
    return manager, PACKAGE_SPECS[manager]


# ---------------------------------------------------------------------------
# System packages: prerequisites, JDK, VS Code
# ---------------------------------------------------------------------------

def install_prerequisites(on_output=None):
    """Install curl, unzip, GLU libs and OpenJDK via the native package manager."""
    manager, spec = _manager_spec()
    _emit(on_output, "[akm] Refreshing package lists (%s)..." % manager)
    _require_ok(run_as_root(spec["update"], on_output=on_output), "Package list refresh")
    _emit(on_output, "[akm] Installing prerequisites: %s" % ", ".join(spec["prereqs"]))
    _require_ok(run_as_root(spec["install"] + spec["prereqs"], on_output=on_output), "Prerequisite install")
    return list(spec["prereqs"])


def install_jdk(on_output=None):
    """Install OpenJDK 17 via the native package manager."""
    manager, spec = _manager_spec()
    _emit(on_output, "[akm] Installing OpenJDK (%s)..." % manager)
    _require_ok(run_as_root(spec["update"], on_output=on_output), "Package list refresh")
    _require_ok(run_as_root(spec["install"] + spec["jdk"], on_output=on_output), "OpenJDK install")
    return list(spec["jdk"])


_VSCODE_SCRIPTS = {
    "apt": r"""set -e
apt-get update
apt-get install -y curl gnupg apt-transport-https
install -d -m 0755 /etc/apt/keyrings
curl -fsSL https://packages.microsoft.com/keys/microsoft.asc | gpg --dearmor --yes -o /etc/apt/keyrings/packages.microsoft.gpg
chmod 644 /etc/apt/keyrings/packages.microsoft.gpg
echo "deb [arch=amd64,arm64,armhf signed-by=/etc/apt/keyrings/packages.microsoft.gpg] https://packages.microsoft.com/repos/code stable main" > /etc/apt/sources.list.d/vscode.list
apt-get update
apt-get install -y code
""",
    "dnf": r"""set -e
rpm --import https://packages.microsoft.com/keys/microsoft.asc
cat > /etc/yum.repos.d/vscode.repo <<'EOF'
[code]
name=Visual Studio Code
baseurl=https://packages.microsoft.com/yumrepos/vscode
enabled=1
autorefresh=1
type=rpm-md
gpgcheck=1
gpgkey=https://packages.microsoft.com/keys/microsoft.asc
EOF
dnf install -y code
""",
    "zypper": r"""set -e
rpm --import https://packages.microsoft.com/keys/microsoft.asc
zypper addrepo https://packages.microsoft.com/yumrepos/vscode vscode
zypper --gpg-auto-import-keys refresh
zypper --non-interactive install code
""",
    "pacman": r"""set -e
pacman -Sy --noconfirm
pacman -S --noconfirm --needed code
""",
}


def install_vscode(on_output=None):
    """Install Visual Studio Code via the native repo or package."""
    if shutil.which("code"):
        _emit(on_output, "[akm] VS Code is already installed; skipping.")
        return False
    manager, _spec = _manager_spec()
    script = _VSCODE_SCRIPTS.get(manager)
    if not script:
        raise InstallerError("No VS Code install recipe for package manager: %s" % manager)
    _emit(on_output, "[akm] Installing VS Code (%s)..." % manager)
    _require_ok(run_as_root(["bash", "-c", script], on_output=on_output), "VS Code install")
    return True


def install_vscode_extensions(extensions=None, on_output=None):
    """Install VS Code extensions with `code --install-extension`."""
    extensions = list(extensions or [])
    if not extensions:
        return []
    code = shutil.which("code")
    if not code:
        raise InstallerError("VS Code (`code`) was not found in PATH.")
    installed = []
    for ext in extensions:
        _emit(on_output, "[akm] Installing VS Code extension: %s" % ext)
        result = run_streamed([code, "--install-extension", ext, "--force"], on_output=on_output)
        if result["returncode"] != 0:
            _emit(on_output, "[akm] Warning: extension install failed for %s" % ext)
        else:
            installed.append(ext)
    return installed


# ---------------------------------------------------------------------------
# Android command-line tools
# ---------------------------------------------------------------------------

def _http_get(url, timeout=20):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def _best_cmdline_tools_url_from_xml(data):
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return None
    best = None  # (revision, filename)
    for package in root.iter("remotePackage"):
        path = package.attrib.get("path", "")
        if not path.startswith("cmdline-tools"):
            continue
        for url_el in package.iter("url"):
            text = (url_el.text or "").strip()
            match = CMDLINE_TOOLS_URL_RE.search(text)
            if not match:
                continue
            version = int(match.group(1))
            if best is None or version > best[0]:
                best = (version, text)
    if not best:
        return None
    url = best[1]
    if not url.startswith("http"):
        url = CMDLINE_TOOLS_DOWNLOAD_BASE + url.lstrip("/")
    return url


def fetch_latest_cmdline_tools_url(on_output=None):
    """Find the newest commandlinetools-linux-*_latest.zip URL from Google."""
    for repo_url in CMDLINE_TOOLS_REPO_URLS:
        try:
            data = _http_get(repo_url)
            url = _best_cmdline_tools_url_from_xml(data)
            if url:
                _emit(on_output, "[akm] Resolved command-line tools from repository XML: %s" % url)
                return url
        except (urllib.error.URLError, OSError, ValueError) as exc:
            _emit(on_output, "[akm] Could not read %s: %s" % (repo_url, exc))

    # Fallback: scrape the official download page for the zip filename.
    try:
        html = _http_get(CMDLINE_TOOLS_PAGE_URL).decode("utf-8", errors="replace")
        matches = CMDLINE_TOOLS_URL_RE.findall(html)
        if matches:
            version = max(int(v) for v in matches)
            url = "%scommandlinetools-linux-%d_latest.zip" % (CMDLINE_TOOLS_DOWNLOAD_BASE, version)
            _emit(on_output, "[akm] Resolved command-line tools from download page: %s" % url)
            return url
    except (urllib.error.URLError, OSError, ValueError) as exc:
        _emit(on_output, "[akm] Could not read %s: %s" % (CMDLINE_TOOLS_PAGE_URL, exc))

    url = "%scommandlinetools-linux-%s_latest.zip" % (
        CMDLINE_TOOLS_DOWNLOAD_BASE,
        FALLBACK_CMDLINE_TOOLS_VERSION,
    )
    _emit(on_output, "[akm] Warning: using fallback command-line tools URL: %s" % url)
    return url


def download_file(url, dest_path, on_output=None, chunk_size=256 * 1024):
    """Download a file with simple progress messages."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        response = urllib.request.urlopen(request, timeout=60)
    except (urllib.error.URLError, OSError) as exc:
        raise InstallerError("Download failed: %s (%s)" % (url, exc))
    done = 0
    last_pct = -10
    try:
        with response, open(dest_path, "wb") as fh:
            total = int(response.headers.get("Content-Length") or 0)
            while True:
                chunk = response.read(chunk_size)
                if not chunk:
                    break
                fh.write(chunk)
                done += len(chunk)
                if total:
                    pct = int(done * 100 / total)
                    if pct >= last_pct + 10:
                        last_pct = pct
                        _emit(on_output, "[akm] Downloading: %d%% (%d / %d bytes)" % (pct, done, total))
    except (urllib.error.URLError, OSError) as exc:
        raise InstallerError("Download interrupted: %s (%s)" % (url, exc))
    if done == 0:
        raise InstallerError("Downloaded file is empty: %s" % url)
    _emit(on_output, "[akm] Downloaded %d bytes." % done)
    return dest_path


def extract_cmdline_tools(zip_path, sdk_root=None, on_output=None):
    """Extract the zip into $SDK/cmdline-tools/latest (fixing nested folders)."""
    sdk_root = sdk_root or sd.get_android_home()
    sdk_root = os.path.expanduser(sdk_root)
    cmdline_dir = os.path.join(sdk_root, "cmdline-tools")
    os.makedirs(cmdline_dir, exist_ok=True)
    tmp_dir = tempfile.mkdtemp(prefix="akm-cmdline-")
    try:
        try:
            with zipfile.ZipFile(zip_path) as zf:
                zf.extractall(tmp_dir)
        except (zipfile.BadZipFile, OSError) as exc:
            raise InstallerError("Could not extract command-line tools zip: %s" % exc)

        sdkmanager_path = None
        for dirpath, _dirnames, filenames in os.walk(tmp_dir):
            if os.path.basename(dirpath) == "bin" and "sdkmanager" in filenames:
                sdkmanager_path = os.path.join(dirpath, "sdkmanager")
                break
        if not sdkmanager_path:
            raise InstallerError("The downloaded zip does not contain cmdline-tools/bin/sdkmanager.")

        # The folder containing bin/ becomes .../cmdline-tools/latest.
        # This also fixes zips with cmdline-tools/cmdline-tools/bin layout.
        source_root = os.path.dirname(os.path.dirname(sdkmanager_path))
        target = os.path.join(cmdline_dir, "latest")
        if os.path.exists(target):
            _safe_rmtree(target)
        shutil.move(source_root, target)
        _chmod_bin(os.path.join(target, "bin"))
        _emit(on_output, "[akm] Command-line tools installed at %s" % target)
        return target
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def install_cmdline_tools(on_output=None, sdk_root=None, zip_url=None):
    """Download and install the latest Android command-line tools."""
    sdk_root = sdk_root or sd.get_android_home()
    url = zip_url or fetch_latest_cmdline_tools_url(on_output)
    tmp_dir = tempfile.mkdtemp(prefix="akm-download-")
    zip_path = os.path.join(tmp_dir, "commandlinetools.zip")
    try:
        _emit(on_output, "[akm] Downloading command-line tools from %s" % url)
        download_file(url, zip_path, on_output)
        return extract_cmdline_tools(zip_path, sdk_root, on_output)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def sdkmanager_bin(sdk_root=None):
    """Return the path to sdkmanager, or None."""
    sdk_root = sdk_root or sd.get_android_home()
    candidates = [
        os.path.join(sdk_root, "cmdline-tools", "latest", "bin", "sdkmanager"),
        os.path.join(sdk_root, "tools", "bin", "sdkmanager"),
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    return shutil.which("sdkmanager", path=sdk_env(sdk_root).get("PATH"))


def avdmanager_bin(sdk_root=None):
    """Return the path to avdmanager, or None."""
    sdk_root = sdk_root or sd.get_android_home()
    candidates = [
        os.path.join(sdk_root, "cmdline-tools", "latest", "bin", "avdmanager"),
        os.path.join(sdk_root, "tools", "bin", "avdmanager"),
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    return shutil.which("avdmanager", path=sdk_env(sdk_root).get("PATH"))


def accept_licenses(on_output=None, sdk_root=None):
    """Auto-accept all Android SDK licenses."""
    sdkmanager = sdkmanager_bin(sdk_root)
    if not sdkmanager:
        raise InstallerError("sdkmanager not found. Install the command-line tools first.")
    _emit(on_output, "[akm] Accepting Android SDK licenses...")
    result = run_streamed(
        [sdkmanager, "--licenses"],
        on_output=on_output,
        env=sdk_env(sdk_root),
        input_data="y\n" * 200,
    )
    _require_ok(result, "SDK license acceptance")
    return True


def has_pending_licenses(sdk_root=None):
    """Return True when SDK licenses are still waiting for acceptance."""
    sdkmanager = sdkmanager_bin(sdk_root)
    if not sdkmanager:
        return False
    result = run_streamed([sdkmanager, "--licenses"], env=sdk_env(sdk_root), input_data="n\n")
    text = result.get("output", "")
    if "All SDK package licenses accepted" in text:
        return False
    lowered = text.lower()
    if "accept? (y/n)" in lowered or "not accepted" in lowered:
        return True
    return False


def list_sdk_packages(sdk_root=None, on_output=None):
    """List installed and available SDK packages from `sdkmanager --list`."""
    sdkmanager = sdkmanager_bin(sdk_root)
    if not sdkmanager:
        raise InstallerError("sdkmanager not found. Install the command-line tools first.")
    result = run_streamed([sdkmanager, "--list"], on_output=on_output, env=sdk_env(sdk_root))
    _require_ok(result, "SDK package listing")
    installed, available = [], []
    section = None
    for raw in result["output"].splitlines():
        line = raw.strip()
        if line.startswith("Installed packages:"):
            section = "installed"
            continue
        if line.startswith("Available Packages:"):
            section = "available"
            continue
        if section not in ("installed", "available"):
            continue
        if not line or "|" not in line:
            continue
        if line.startswith("Path") or line.startswith("---"):
            continue
        parts = [part.strip() for part in line.split("|")]
        if len(parts) < 3:
            continue
        entry = {
            "path": parts[0],
            "version": parts[1],
            "description": parts[2],
            "location": parts[3] if len(parts) > 3 else "",
        }
        if section == "installed":
            installed.append(entry)
        else:
            available.append(entry)
    return {"installed": installed, "available": available}


def _version_key(value):
    numbers = [int(n) for n in re.findall(r"\d+", value or "")]
    return tuple(numbers) if numbers else (0,)


def resolve_install_targets(sdk_root=None, system_image=DEFAULT_SYSTEM_IMAGE, include_emulator=True):
    """Pick the latest platform, build-tools and default system image."""
    listing = list_sdk_packages(sdk_root)
    entries = listing["installed"] + listing["available"]
    targets = ["platform-tools"]

    platforms = []
    for entry in entries:
        path = entry["path"]
        if path.startswith("platforms;android-"):
            suffix = path.rsplit("android-", 1)[-1]
            numbers = re.findall(r"\d+", suffix)
            if numbers:
                platforms.append((int(numbers[0]), path))
    if platforms:
        targets.append(max(platforms, key=lambda item: item[0])[1])
    else:
        targets.append("platforms;android-35")

    build_tools = {e["path"] for e in entries if e["path"].startswith("build-tools;")}
    if build_tools:
        targets.append(max(build_tools, key=lambda p: _version_key(p.split(";")[-1])))
    else:
        targets.append("build-tools;35.0.0")

    if include_emulator:
        targets.append("emulator")
    targets.append(system_image)

    unique = []
    for item in targets:
        if item not in unique:
            unique.append(item)
    return unique


def install_sdk_packages(packages, on_output=None, sdk_root=None):
    """Install one or more SDK packages with sdkmanager."""
    packages = list(packages)
    if not packages:
        return []
    sdkmanager = sdkmanager_bin(sdk_root)
    if not sdkmanager:
        raise InstallerError("sdkmanager not found. Install the command-line tools first.")
    _emit(on_output, "[akm] Installing SDK packages: %s" % ", ".join(packages))
    result = run_streamed([sdkmanager] + packages, on_output=on_output, env=sdk_env(sdk_root))
    _require_ok(result, "SDK package install")
    return packages


def uninstall_sdk_package(package, on_output=None, sdk_root=None):
    """Remove one SDK package with sdkmanager --uninstall."""
    sdkmanager = sdkmanager_bin(sdk_root)
    if not sdkmanager:
        raise InstallerError("sdkmanager not found.")
    _emit(on_output, "[akm] Removing SDK package: %s" % package)
    result = run_streamed([sdkmanager, "--uninstall", package], on_output=on_output, env=sdk_env(sdk_root))
    _require_ok(result, "SDK package removal")
    return package


# ---------------------------------------------------------------------------
# AVD management
# ---------------------------------------------------------------------------

def avd_home():
    """Return the directory holding AVD .ini files and .avd folders."""
    return os.environ.get("ANDROID_AVD_HOME") or os.path.join(os.path.expanduser("~"), ".android", "avd")


def create_avd(name, system_image=DEFAULT_SYSTEM_IMAGE, device=DEFAULT_AVD_DEVICE,
               on_output=None, sdk_root=None):
    """Create an AVD; retries without the device profile if it is unknown."""
    avdmanager = avdmanager_bin(sdk_root)
    if not avdmanager:
        raise InstallerError("avdmanager not found. Install the command-line tools first.")
    env = sdk_env(sdk_root)
    attempts = [["-d", device], []] if device else [[]]
    last_output = ""
    for extra in attempts:
        cmd = [avdmanager, "create", "avd", "-n", name, "-k", system_image, "--force"] + extra
        _emit(on_output, "[akm] Creating AVD %s (%s)..." % (name, system_image))
        result = run_streamed(cmd, on_output=on_output, env=env, input_data="no\n")
        if result["returncode"] == 0:
            _emit(on_output, "[akm] AVD '%s' created." % name)
            return name
        last_output = result.get("output", "")
    raise InstallerError("Could not create AVD '%s'.\n%s" % (name, _tail(last_output)))


def list_avds(sdk_root=None):
    """List AVDs using avdmanager, falling back to scanning ~/.android/avd."""
    avds = []
    avdmanager = avdmanager_bin(sdk_root)
    if avdmanager:
        result = run_streamed([avdmanager, "list", "avd"], env=sdk_env(sdk_root))
        current = {}
        for raw in result["output"].splitlines():
            line = raw.strip()
            if not line:
                continue
            if line.startswith("Name:"):
                if current.get("name"):
                    avds.append(current)
                current = {"name": line.split(":", 1)[1].strip(), "path": "", "target": "", "based_on": ""}
            elif current:
                for key, label in (("path", "Path:"), ("target", "Target:"), ("based_on", "Based on:")):
                    if line.startswith(label):
                        current[key] = line.split(":", 1)[1].strip()
        if current.get("name"):
            avds.append(current)

    if not avds:
        base = avd_home()
        if os.path.isdir(base):
            for filename in sorted(os.listdir(base)):
                if filename.endswith(".ini"):
                    name = filename[:-4]
                    avds.append({
                        "name": name,
                        "path": os.path.join(base, name + ".avd"),
                        "target": "",
                        "based_on": "",
                    })
    return avds


def delete_avd(name, on_output=None, sdk_root=None):
    """Delete an AVD by name."""
    avdmanager = avdmanager_bin(sdk_root)
    if avdmanager:
        result = run_streamed([avdmanager, "delete", "avd", "-n", name],
                              on_output=on_output, env=sdk_env(sdk_root))
        if result["returncode"] == 0:
            _emit(on_output, "[akm] AVD '%s' deleted." % name)
            return True
    base = avd_home()
    removed = False
    ini_path = os.path.join(base, name + ".ini")
    avd_dir = os.path.join(base, name + ".avd")
    if os.path.isdir(avd_dir):
        _safe_rmtree(avd_dir)
        removed = True
    if os.path.isfile(ini_path):
        os.remove(ini_path)
        removed = True
    if not removed:
        raise InstallerError("AVD '%s' was not found." % name)
    _emit(on_output, "[akm] AVD '%s' deleted." % name)
    return True


# ---------------------------------------------------------------------------
# Shell profile block (idempotent)
# ---------------------------------------------------------------------------

_BLOCK_RE = re.compile(
    r"^# >>> AKM ANDROID MANAGER >>>.*?^# <<< AKM ANDROID MANAGER <<<[ \t]*\n?",
    re.S | re.M,
)


def build_shell_block(sdk_root=None, java_home=None):
    """Build the delimited export block."""
    sdk_root = os.path.expanduser(sdk_root or sd.get_android_home())
    java_home = java_home if java_home is not None else sd.get_java_home()
    lines = [
        sd.BLOCK_START,
        'export ANDROID_HOME="%s"' % sdk_root,
        'export ANDROID_SDK_ROOT="$ANDROID_HOME"',
    ]
    if java_home:
        lines.append('export JAVA_HOME="%s"' % os.path.expanduser(java_home))
        lines.append('export PATH="$JAVA_HOME/bin:$PATH"')
    lines.append(
        'export PATH="$ANDROID_HOME/cmdline-tools/latest/bin:$ANDROID_HOME/platform-tools:'
        '$ANDROID_HOME/emulator:$PATH"'
    )
    lines.append(sd.BLOCK_END)
    return "\n".join(lines) + "\n"


def _read_text(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def _write_text(path, text):
    parent = os.path.dirname(path)
    if parent and not os.path.isdir(parent):
        os.makedirs(parent, exist_ok=True)
    mode = None
    if os.path.exists(path):
        try:
            mode = os.stat(path).st_mode & 0o777
        except OSError:
            mode = None
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    if mode is not None:
        try:
            os.chmod(path, mode)
        except OSError:
            pass


def _resolve_profiles(profiles=None):
    if profiles is None:
        return sd.shell_profile_paths()
    return [os.path.expanduser(p) for p in profiles]


def inject_shell_block(profiles=None, sdk_root=None, java_home=None, on_output=None):
    """Add or replace the AKM block in ~/.bashrc, ~/.zshrc, ~/.profile."""
    block = build_shell_block(sdk_root, java_home)
    changed = []
    for path in _resolve_profiles(profiles):
        old = _read_text(path)
        without = _BLOCK_RE.sub("", old) if old else ""
        body = without.rstrip("\n")
        new = (body + "\n\n" + block) if body else block
        new = re.sub(r"\n{3,}", "\n\n", new)
        if new != old:
            _write_text(path, new)
            changed.append(path)
            _emit(on_output, "[akm] Updated shell profile: %s" % path)
        else:
            _emit(on_output, "[akm] Shell profile already up to date: %s" % path)
    return changed


def remove_shell_block(profiles=None, on_output=None):
    """Strip only the AKM block from the shell profiles."""
    changed = []
    for path in _resolve_profiles(profiles):
        old = _read_text(path)
        if not old:
            continue
        new = _BLOCK_RE.sub("", old)
        new = re.sub(r"\n{3,}", "\n\n", new).rstrip("\n")
        new = new + "\n" if new else ""
        if new != old:
            _write_text(path, new)
            changed.append(path)
            _emit(on_output, "[akm] Removed AKM block from: %s" % path)
    return changed


# ---------------------------------------------------------------------------
# Full install
# ---------------------------------------------------------------------------

def install_all(on_output=None, sdk_root=None, do_prereqs=True, do_vscode=True,
                vscode_extensions=None, include_emulator=True,
                system_image=DEFAULT_SYSTEM_IMAGE, do_avd=True,
                avd_name=DEFAULT_AVD_NAME, do_profiles=True):
    """Run the complete one-click setup and return a summary dict."""
    sdk_root = os.path.expanduser(sdk_root or sd.get_android_home())
    summary = {"sdk_root": sdk_root, "prereqs": [], "vscode_installed": False,
               "extensions": [], "packages": [], "avd": None, "profiles": []}

    _emit(on_output, "[akm] Starting full install. SDK root: %s" % sdk_root)
    if do_prereqs:
        summary["prereqs"] = install_prerequisites(on_output)
    if do_vscode:
        summary["vscode_installed"] = install_vscode(on_output)
        if vscode_extensions:
            summary["extensions"] = install_vscode_extensions(vscode_extensions, on_output)

    install_cmdline_tools(on_output=on_output, sdk_root=sdk_root)
    accept_licenses(on_output=on_output, sdk_root=sdk_root)

    targets = resolve_install_targets(sdk_root=sdk_root, system_image=system_image,
                                      include_emulator=include_emulator)
    summary["packages"] = install_sdk_packages(targets, on_output=on_output, sdk_root=sdk_root)

    if do_avd:
        try:
            summary["avd"] = create_avd(avd_name, system_image=system_image,
                                        on_output=on_output, sdk_root=sdk_root)
        except InstallerError as exc:
            _emit(on_output, "[akm] Warning: %s" % exc)
            summary["avd_error"] = str(exc)

    if do_profiles:
        summary["profiles"] = inject_shell_block(sdk_root=sdk_root, on_output=on_output)

    _emit(on_output, "[akm] Full install finished.")
    return summary


# ---------------------------------------------------------------------------
# Doctor mode (Fix)
# ---------------------------------------------------------------------------

def _find_lock_files(base=None):
    base = base or avd_home()
    found = []
    if not os.path.isdir(base):
        return found
    for dirpath, dirnames, filenames in os.walk(base):
        for name in list(dirnames) + list(filenames):
            if name.endswith(".lock"):
                found.append(os.path.join(dirpath, name))
    return found


def clear_avd_locks(on_output=None):
    """Remove stale AVD .lock files/folders."""
    locks = _find_lock_files()
    removed = []
    for path in locks:
        try:
            if os.path.isdir(path) and not os.path.islink(path):
                _safe_rmtree(path)
            else:
                os.remove(path)
            removed.append(path)
            _emit(on_output, "[akm] Removed stale lock: %s" % path)
        except OSError as exc:
            _emit(on_output, "[akm] Could not remove %s: %s" % (path, exc))
    if not removed:
        _emit(on_output, "[akm] No stale AVD lock files found.")
    return removed


def fix_cmdline_tools(sdk_root=None, on_output=None):
    """Move a broken cmdline-tools layout into cmdline-tools/latest."""
    sdk_root = os.path.expanduser(sdk_root or sd.get_android_home())
    latest = os.path.join(sdk_root, "cmdline-tools", "latest")
    if os.path.isfile(os.path.join(latest, "bin", "sdkmanager")):
        _emit(on_output, "[akm] cmdline-tools/latest is already valid.")
        return latest

    cmdline_dir = os.path.join(sdk_root, "cmdline-tools")
    os.makedirs(cmdline_dir, exist_ok=True)

    candidates = []
    for dirpath, _dirnames, filenames in os.walk(cmdline_dir):
        if os.path.basename(dirpath) != "bin" or "sdkmanager" not in filenames:
            continue
        candidate = os.path.dirname(dirpath)
        abs_candidate = os.path.abspath(candidate)
        abs_latest = os.path.abspath(latest)
        if abs_candidate == abs_latest:
            continue
        if abs_candidate.startswith(abs_latest + os.sep):
            continue
        if candidate not in candidates:
            candidates.append(candidate)

    if not candidates:
        _emit(on_output, "[akm] No usable cmdline-tools found; downloading them again...")
        return install_cmdline_tools(on_output=on_output, sdk_root=sdk_root)

    source = candidates[0]
    if os.path.exists(latest):
        _safe_rmtree(latest)

    if os.path.abspath(source) == os.path.abspath(cmdline_dir):
        # Old layout: SDK/cmdline-tools/bin -> move contents into latest/.
        os.makedirs(latest, exist_ok=True)
        for entry in os.listdir(cmdline_dir):
            if entry == "latest":
                continue
            shutil.move(os.path.join(cmdline_dir, entry), os.path.join(latest, entry))
    else:
        # Nested layout: SDK/cmdline-tools/cmdline-tools/bin -> latest/bin.
        shutil.move(source, latest)

    _chmod_bin(os.path.join(latest, "bin"))
    _emit(on_output, "[akm] Repaired cmdline-tools layout: %s" % latest)
    return latest


def fix_kvm_permissions(on_output=None):
    """Add the current user to the kvm group."""
    info = sd.check_kvm()
    if not info["device_exists"]:
        raise InstallerError("/dev/kvm does not exist. Enable virtualization (VT-x / AMD-V) in BIOS first.")
    if info["in_group"]:
        _emit(on_output, "[akm] User is already in the kvm group.")
        if not info["accessible"]:
            _emit(on_output, "[akm] /dev/kvm is not writable. Log out and back in, or check udev rules.")
        return True
    user = getpass.getuser() or os.environ.get("USER") or ""
    if not user:
        raise InstallerError("Could not determine the current user name.")
    _emit(on_output, "[akm] Adding user '%s' to the kvm group..." % user)
    result = run_as_root(["usermod", "-aG", "kvm", user], on_output=on_output)
    _require_ok(result, "Adding user to kvm group")
    _emit(on_output, "[akm] Done. Log out and back in to apply the new group.")
    return True


def doctor_checks(sdk_root=None):
    """Return a list of diagnostic checks with fix ids."""
    sdk_root = os.path.expanduser(sdk_root or sd.get_android_home())
    checks = []

    # 1. cmdline-tools/latest layout
    sdkmanager = sdkmanager_bin(sdk_root)
    checks.append({
        "id": "cmdline_tools",
        "title": "Command-line tools (cmdline-tools/latest)",
        "ok": bool(sdkmanager),
        "detail": sdkmanager or "sdkmanager not found in cmdline-tools/latest/bin",
        "fix_id": "cmdline_tools",
        "fix_label": "Repair layout",
    })

    # 2. SDK licenses
    if sdkmanager:
        pending = has_pending_licenses(sdk_root)
        checks.append({
            "id": "licenses",
            "title": "SDK licenses",
            "ok": not pending,
            "detail": "Pending licenses need acceptance" if pending else "All SDK licenses accepted",
            "fix_id": "licenses",
            "fix_label": "Accept licenses",
        })

    # 3. Shell profile block
    profiles = sd.check_shell_profiles()
    missing = [name for name, present in profiles.items() if not present]
    checks.append({
        "id": "shell_block",
        "title": "ANDROID_HOME / JAVA_HOME / PATH shell block",
        "ok": not missing,
        "detail": "All shell profiles updated" if not missing else "Missing in: %s" % ", ".join(missing),
        "fix_id": "shell_block",
        "fix_label": "Inject block",
    })

    # 4. KVM
    kvm = sd.check_kvm()
    kvm_ok = bool(kvm["device_exists"] and kvm["in_group"])
    if kvm["device_exists"] and kvm["in_group"] and not kvm["accessible"]:
        kvm_detail = "/dev/kvm exists and user is in kvm group, but access denied (check udev / re-login)"
    else:
        kvm_detail = "/dev/kvm exists" if kvm["device_exists"] else "/dev/kvm missing (enable virtualization in BIOS)"
        if kvm["device_exists"]:
            kvm_detail += ", user in kvm group" if kvm["in_group"] else ", user not in kvm group"
    checks.append({
        "id": "kvm",
        "title": "KVM acceleration (/dev/kvm + kvm group)",
        "ok": kvm_ok,
        "detail": kvm_detail,
        "fix_id": "kvm",
        "fix_label": "Fix permissions",
    })

    # 5. Stale AVD locks
    locks = _find_lock_files()
    checks.append({
        "id": "avd_locks",
        "title": "Stale AVD lock files",
        "ok": not locks,
        "detail": "No stale locks found" if not locks else "%d lock file(s) in ~/.android/avd" % len(locks),
        "fix_id": "avd_locks",
        "fix_label": "Remove locks",
    })

    # 6. Java / JDK
    java = sd.check_java()
    checks.append({
        "id": "java",
        "title": "OpenJDK",
        "ok": bool(java["installed"]),
        "detail": ("Java %s at %s" % (java["version"], java["path"])) if java["installed"] else "Java not found in PATH",
        "fix_id": "java",
        "fix_label": "Install OpenJDK 17",
    })

    return checks


_FIX_HANDLERS = {
    "cmdline_tools": lambda sdk_root, on_output: fix_cmdline_tools(sdk_root, on_output),
    "licenses": lambda sdk_root, on_output: accept_licenses(on_output, sdk_root),
    "shell_block": lambda sdk_root, on_output: inject_shell_block(sdk_root=sdk_root, on_output=on_output),
    "kvm": lambda sdk_root, on_output: fix_kvm_permissions(on_output),
    "avd_locks": lambda sdk_root, on_output: clear_avd_locks(on_output),
    "java": lambda sdk_root, on_output: install_jdk(on_output),
}


def apply_fix(fix_id, on_output=None, sdk_root=None):
    """Run one doctor fix by id."""
    handler = _FIX_HANDLERS.get(fix_id)
    if not handler:
        raise InstallerError("Unknown fix id: %s" % fix_id)
    return handler(os.path.expanduser(sdk_root or sd.get_android_home()), on_output)


def fix_all(on_output=None, sdk_root=None):
    """Apply every available fix for checks that currently fail."""
    sdk_root = os.path.expanduser(sdk_root or sd.get_android_home())
    results = []
    for check in doctor_checks(sdk_root):
        if check["ok"] or not check.get("fix_id"):
            continue
        _emit(on_output, "[akm] Fixing: %s" % check["title"])
        try:
            apply_fix(check["fix_id"], on_output=on_output, sdk_root=sdk_root)
            results.append({"id": check["id"], "ok": True, "detail": "Fixed"})
        except Exception as exc:
            _emit(on_output, "[akm] Fix failed for %s: %s" % (check["id"], exc))
            results.append({"id": check["id"], "ok": False, "detail": str(exc)})
    return results


# ---------------------------------------------------------------------------
# Clean uninstall
# ---------------------------------------------------------------------------

def _validate_removal_path(path):
    """Refuse to delete /, the home directory or shallow paths."""
    path = os.path.abspath(os.path.expanduser(path))
    home = os.path.abspath(os.path.expanduser("~"))
    if path in ("/", home):
        raise InstallerError("Refusing to remove unsafe path: %s" % path)
    parts = [p for p in path.split(os.sep) if p]
    if len(parts) < 2:
        raise InstallerError("Refusing to remove unsafe path: %s" % path)
    return path


def uninstall(on_output=None, sdk_root=None, remove_sdk=True, remove_avd_home=True,
              strip_profiles=True, remove_vscode=False, remove_jdk=False):
    """Clean uninstall of the SDK, AVD data, shell blocks and optional packages."""
    sdk_root = _validate_removal_path(sdk_root or sd.get_android_home())
    removed = []

    if remove_sdk:
        if os.path.exists(sdk_root):
            _emit(on_output, "[akm] Removing SDK: %s" % sdk_root)
            _safe_rmtree(sdk_root)
            removed.append(sdk_root)
        else:
            _emit(on_output, "[akm] SDK folder not found; nothing to remove.")

    if remove_avd_home:
        avd_dir = os.path.join(os.path.expanduser("~"), ".android")
        if os.path.exists(avd_dir):
            _emit(on_output, "[akm] Removing ~/.android ...")
            _safe_rmtree(avd_dir)
            removed.append(avd_dir)

    if strip_profiles:
        changed = remove_shell_block(on_output=on_output)
        removed.extend(changed)

    manager, spec = _manager_spec()
    if remove_vscode and shutil.which("code"):
        _emit(on_output, "[akm] Uninstalling VS Code (%s)..." % manager)
        _require_ok(run_as_root(spec["remove"] + spec["vscode"], on_output=on_output), "VS Code removal")
        removed.append("code")

    if remove_jdk:
        _emit(on_output, "[akm] Uninstalling OpenJDK (%s)..." % manager)
        _require_ok(run_as_root(spec["remove"] + spec["jdk"], on_output=on_output), "OpenJDK removal")
        removed.extend(spec["jdk"])

    _emit(on_output, "[akm] Uninstall finished.")
    return {"removed": removed}
