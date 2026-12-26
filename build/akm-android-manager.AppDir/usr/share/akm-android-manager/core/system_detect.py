"""System detection for AKM Android Dev Manager.

Standard library only. Detects the Linux distribution, package manager,
installed Android/Java/VS Code tooling, KVM access and shell profile setup.
"""
from __future__ import annotations

import grp
import os
import platform
import re
import shutil
import subprocess

ANDROID_HOME_DEFAULT = os.path.join(os.path.expanduser("~"), "Android", "Sdk")

BLOCK_START = "# >>> AKM ANDROID MANAGER >>>"
BLOCK_END = "# <<< AKM ANDROID MANAGER <<<"

# Profile files relative to the user's home directory.
PROFILE_NAMES = (".bashrc", ".zshrc", ".profile")

JAVA_OVERRIDE_VARS = ("JAVA_HOME",)

# Distro ID -> package manager name.
MANAGER_BY_ID = {
    # Debian family
    "ubuntu": "apt",
    "ubuntu-mate": "apt",
    "debian": "apt",
    "linuxmint": "apt",
    "pop": "apt",
    "elementary": "apt",
    "zorin": "apt",
    "kali": "apt",
    "raspbian": "apt",
    "devuan": "apt",
    # Fedora family
    "fedora": "dnf",
    "rhel": "dnf",
    "centos": "dnf",
    "rocky": "dnf",
    "almalinux": "dnf",
    "nobara": "dnf",
    "ol": "dnf",
    # Arch family
    "arch": "pacman",
    "manjaro": "pacman",
    "endeavouros": "pacman",
    "garuda": "pacman",
    "artix": "pacman",
    "cachyos": "pacman",
    # SUSE family
    "opensuse": "zypper",
    "opensuse-leap": "zypper",
    "opensuse-tumbleweed": "zypper",
    "opensuse-microos": "zypper",
    "suse": "zypper",
    "sles": "zypper",
}

FAMILY_BY_MANAGER = {
    "apt": "debian",
    "dnf": "fedora",
    "pacman": "arch",
    "zypper": "suse",
}


def _run(cmd, timeout=15):
    """Run a short command and return (returncode, stdout, stderr)."""
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            text=True,
            errors="replace",
            timeout=timeout,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except (OSError, subprocess.SubprocessError) as exc:
        return 127, "", str(exc)


# ---------------------------------------------------------------------------
# OS / distro detection
# ---------------------------------------------------------------------------

def parse_os_release(path="/etc/os-release"):
    """Parse an os-release file into a dict of KEY -> value."""
    info = {}
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for raw in fh:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                    value = value[1:-1]
                info[key.strip()] = value.replace("\\\"", "\"")
    except OSError:
        pass
    return info


def detect_arch():
    """Return the machine architecture from uname -m."""
    machine = platform.machine() or ""
    return machine or "unknown"


def detect_package_manager(os_info=None):
    """Map the distro to a native package manager (apt/dnf/pacman/zypper)."""
    os_info = os_info or parse_os_release()
    ids = [os_info.get("ID", "").lower()]
    for token in re.split(r"\s+", os_info.get("ID_LIKE", "").lower()):
        if token:
            ids.append(token)
    for distro_id in ids:
        manager = MANAGER_BY_ID.get(distro_id)
        if manager:
            return manager
    # Last resort: whatever package manager binary exists.
    for binary, manager in (("apt-get", "apt"), ("dnf", "dnf"), ("pacman", "pacman"), ("zypper", "zypper")):
        if shutil.which(binary):
            return manager
    return None


def get_os_info():
    """Return OS/distro details and the detected package manager."""
    os_info = parse_os_release()
    manager = detect_package_manager(os_info)
    return {
        "id": os_info.get("ID", "unknown"),
        "id_like": os_info.get("ID_LIKE", ""),
        "name": os_info.get("NAME", os_info.get("PRETTY_NAME", "Unknown Linux")),
        "pretty_name": os_info.get("PRETTY_NAME", "Unknown Linux"),
        "version_id": os_info.get("VERSION_ID", ""),
        "arch": detect_arch(),
        "family": FAMILY_BY_MANAGER.get(manager, "unknown"),
        "package_manager": manager,
        "supported": manager is not None,
    }


# ---------------------------------------------------------------------------
# SDK / environment helpers
# ---------------------------------------------------------------------------

def get_android_home():
    """Return the Android SDK root (env override or ~/Android/Sdk)."""
    for var in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        value = os.environ.get(var, "").strip()
        if value:
            return os.path.expanduser(value)
    return os.path.join(os.path.expanduser("~"), "Android", "Sdk")


def _java_home_from_binary(binary):
    """Derive JAVA_HOME from a java binary path, resolving symlinks."""
    try:
        real = os.path.realpath(binary)
    except OSError:
        return None
    # .../jre/bin/java -> .../jre/bin -> .../jre -> ... (JDK 8 layout)
    home = os.path.dirname(os.path.dirname(real))
    if os.path.basename(home) == "jre":
        home = os.path.dirname(home)
    if os.path.isdir(home):
        return home
    return None


def get_java_home():
    """Return a usable JAVA_HOME path, or None."""
    env_home = os.environ.get("JAVA_HOME", "").strip()
    if env_home and os.path.isfile(os.path.join(os.path.expanduser(env_home), "bin", "java")):
        return os.path.expanduser(env_home)
    java = shutil.which("java")
    if java:
        return _java_home_from_binary(java)
    return None


def _find_first(candidates):
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return None


# ---------------------------------------------------------------------------
# Toolchain checks
# ---------------------------------------------------------------------------

def check_java():
    """Check OpenJDK installation and version."""
    path = shutil.which("java")
    result = {
        "installed": False,
        "path": path,
        "version": None,
        "major": None,
        "java_home": get_java_home(),
    }
    if not path:
        return result
    _rc, out, err = _run([path, "-version"])
    text = (err or out).strip()
    first = text.splitlines()[0] if text else ""
    match = re.search(r'version "([^"]+)"', first)
    version = match.group(1) if match else None
    major = None
    if version:
        if version.startswith("1."):
            major = version.split(".")[1]
        else:
            major = re.split(r"[.\-+]", version)[0]
    result.update({"installed": True, "version": version, "major": major})
    return result


def check_vscode():
    """Check Visual Studio Code installation and version."""
    path = shutil.which("code") or _find_first([
        "/usr/bin/code",
        "/snap/bin/code",
        os.path.join(os.path.expanduser("~"), ".local", "share", "code", "bin", "code"),
    ])
    result = {"installed": False, "path": path, "version": None}
    if not path:
        return result
    _rc, out, err = _run([path, "--version"], timeout=20)
    first = (out or err).strip().splitlines()[0] if (out or err).strip() else ""
    result.update({"installed": True, "version": first or None})
    return result


def check_sdkmanager():
    """Check Android sdkmanager availability and version."""
    sdk_root = get_android_home()
    path = _find_first([
        os.path.join(sdk_root, "cmdline-tools", "latest", "bin", "sdkmanager"),
        os.path.join(sdk_root, "tools", "bin", "sdkmanager"),
        shutil.which("sdkmanager"),
    ])
    result = {"installed": False, "path": path, "version": None}
    if not path:
        return result
    _rc, out, err = _run([path, "--version"], timeout=30)
    text = (out or err).strip()
    version = text.splitlines()[0].strip() if text else None
    result.update({"installed": True, "version": version})
    return result


def check_adb():
    """Check adb availability and version."""
    sdk_root = get_android_home()
    path = _find_first([
        os.path.join(sdk_root, "platform-tools", "adb"),
        shutil.which("adb"),
    ])
    result = {"installed": False, "path": path, "version": None}
    if not path:
        return result
    _rc, out, err = _run([path, "version"], timeout=15)
    text = (out or err).strip()
    version = None
    match = re.search(r"version\s+([0-9][^\s]*)", text)
    if match:
        version = match.group(1)
    elif text:
        version = text.splitlines()[0]
    result.update({"installed": True, "version": version})
    return result


def check_emulator():
    """Check Android emulator availability and version."""
    sdk_root = get_android_home()
    path = _find_first([
        os.path.join(sdk_root, "emulator", "emulator"),
        shutil.which("emulator"),
    ])
    result = {"installed": False, "path": path, "version": None}
    if not path:
        return result
    _rc, out, err = _run([path, "-version"], timeout=20)
    text = (out or err).strip()
    version = text.splitlines()[0].strip() if text else None
    result.update({"installed": True, "version": version})
    return result


def get_user_groups():
    """Return the set of group names the current user belongs to."""
    groups = set()
    try:
        for gid in os.getgroups():
            try:
                groups.add(grp.getgrgid(gid).gr_name)
            except KeyError:
                pass
    except OSError:
        pass
    try:
        user = os.environ.get("USER") or ""
        name = grp.getgrgid(os.getgid()).gr_name
        groups.add(name)
        if user:
            try:
                groups.add(grp.getgrnam(user).gr_name)
            except KeyError:
                pass
        for entry in grp.getgrall():
            if user and user in entry.gr_mem:
                groups.add(entry.gr_name)
    except (KeyError, OSError):
        pass
    return groups


def check_kvm():
    """Check /dev/kvm existence, access and kvm group membership."""
    device = "/dev/kvm"
    exists = os.path.exists(device)
    groups = get_user_groups()
    in_group = "kvm" in groups
    accessible = bool(exists and os.access(device, os.R_OK | os.W_OK))
    return {
        "device_exists": exists,
        "accessible": accessible,
        "in_group": in_group,
        "groups": sorted(groups),
        "ok": bool(exists and in_group),
    }


def check_paths():
    """Check ANDROID_HOME and SDK directories in the current PATH."""
    env = os.environ
    home = get_android_home()
    path_dirs = [os.path.expanduser(p) for p in env.get("PATH", "").split(os.pathsep) if p]
    needed = {
        "cmdline-tools": os.path.join(home, "cmdline-tools", "latest", "bin"),
        "platform-tools": os.path.join(home, "platform-tools"),
        "emulator": os.path.join(home, "emulator"),
    }
    in_path = {key: (value in path_dirs) for key, value in needed.items()}
    return {
        "android_home": home,
        "android_home_env": env.get("ANDROID_HOME"),
        "android_sdk_root_env": env.get("ANDROID_SDK_ROOT"),
        "android_home_set": bool(env.get("ANDROID_HOME") or env.get("ANDROID_SDK_ROOT")),
        "in_path": in_path,
        "path_ok": bool(in_path["cmdline-tools"] and in_path["platform-tools"]),
    }


def shell_profile_paths(profile_names=PROFILE_NAMES):
    """Return full paths for the shell profile files."""
    home = os.path.expanduser("~")
    return [os.path.join(home, name) for name in profile_names]


def check_shell_profiles():
    """Return {'~/.bashrc': bool, ...} for the AKM block presence."""
    result = {}
    for path in shell_profile_paths():
        present = False
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                content = fh.read()
            present = BLOCK_START in content and BLOCK_END in content
        except OSError:
            present = False
        label = "~/" + os.path.basename(path)
        result[label] = present
    return result


def get_status():
    """Collect the complete system status used by the dashboard."""
    return {
        "os": get_os_info(),
        "java": check_java(),
        "vscode": check_vscode(),
        "sdkmanager": check_sdkmanager(),
        "adb": check_adb(),
        "emulator": check_emulator(),
        "kvm": check_kvm(),
        "paths": check_paths(),
        "shell_profiles": check_shell_profiles(),
        "android_home": get_android_home(),
        "android_home_exists": os.path.isdir(get_android_home()),
    }


if __name__ == "__main__":
    import json

    print(json.dumps(get_status(), indent=2))
