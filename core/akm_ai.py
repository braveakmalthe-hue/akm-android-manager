"""AKM AI Assistant (BYOK Groq) for AKM Android Dev Manager.

Standard library only (urllib.request + json). Stores the user's Groq API
key in ~/.config/akm-android-manager/config.json with 0600 permissions.
The API key is never printed, logged or included in error messages.
"""
from __future__ import annotations

import json
import os
import re
import stat
import time
import urllib.error
import urllib.request

try:
    from . import system_detect as sd
except ImportError:  # pragma: no cover - allows direct script use
    import system_detect as sd


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

GROQ_API_BASE = "https://api.groq.com/openai/v1"

# Preferred chat models, in order. The real list is fetched from Groq
# (GET /models) so retired models never break the assistant.
PREFERRED_MODELS = [
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
    "qwen/qwen3.8-27b",
]
AVAILABLE_MODELS = list(PREFERRED_MODELS)
DEFAULT_MODEL = PREFERRED_MODELS[0]

# Model IDs that are not chat-completion models.
_NON_CHAT_HINTS = (
    "whisper", "tts", "orpheus", "prompt-guard", "safeguard",
    "embed", "rerank", "moderation", "guard",
)


def is_chat_model(model_id):
    """Return True when a Groq model ID can be used for chat completions."""
    name = str(model_id or "").lower()
    if not name:
        return False
    return not any(hint in name for hint in _NON_CHAT_HINTS)


def choose_available_model(models, preferred=None):
    """Pick a chat model from the live list; prefer the saved choice."""
    chat_models = [m for m in (models or []) if is_chat_model(m)]
    if preferred and preferred in chat_models:
        return preferred
    for name in PREFERRED_MODELS:
        if name in chat_models:
            return name
    if chat_models:
        return chat_models[0]
    # No filter matched: fall back to the first model Groq returned.
    for name in (models or []):
        if str(name).strip():
            return str(name)
    return ""


def list_chat_models(api_key=None, timeout=20):
    """Fetch the chat model IDs available for this API key."""
    key = (api_key if api_key is not None else get_api_key()).strip()
    if not key:
        return []
    status, data, _error = _request_json(
        "GET", GROQ_API_BASE + "/models", key, timeout=timeout,
    )
    if status != 200 or not isinstance(data, dict):
        return []
    models = []
    for entry in data.get("data", []) or []:
        if isinstance(entry, dict) and entry.get("id"):
            model_id = str(entry["id"])
            if is_chat_model(model_id):
                models.append(model_id)
    return models

KEY_PREFIX = "gsk_"
USER_AGENT = "AKM-Android-Manager/1.0 (Linux)"
DEFAULT_TERMINAL_LINES = 40
DEFAULT_TIMEOUT = 60

SYSTEM_PROMPT = (
    "You are AKM AI, an expert Linux and Android SDK troubleshooter for the "
    "AKM Android Dev Manager app. The user is on a Linux desktop and wants a "
    "lightweight Android development environment (VS Code, OpenJDK, Android "
    "command-line tools, SDK platform and build-tools) without Android Studio. "
    "This app does NOT use the Android emulator, system images, AVDs or KVM. "
    "Never tell the user to install the emulator, a system image, an AVD, or to "
    "add an emulator folder to PATH. If old terminal output mentions the "
    "emulator, ignore that part. "
    "The app already sets ANDROID_HOME, JAVA_HOME and PATH in the shell profiles. "
    "Do not suggest appending another Android block to ~/.bashrc; suggest the "
    "app's Doctor fix (Inject block) instead when the shell block is missing. "
    "This app has NO command-line tool. Commands like 'akm ...', 'akm doctor', "
    "'akm doctor --inject' or similar do not exist. Never put them in "
    "fix_command. All repairs run from the app buttons (Install & Edit, "
    "Fix (Doctor), Uninstall). If the fix is an app button, leave fix_command "
    "empty and name the tab and button in explanation. "
    "Env values in diagnostics come from the running app process. If the shell "
    "profiles already contain the AKM block but ANDROID_HOME and JAVA_HOME are "
    "empty, the cause is that the app started before the profile was updated. "
    "The fix is to log out and back in, or start the app from a new terminal. "
    "Only put real shell commands (sdkmanager, adb, package managers, ls, cat, "
    "grep, echo, source, etc.) in fix_command. "
    "Use the provided diagnostics JSON to find the cause and give one exact fix. "
    "Reply with a single JSON object and nothing else, with exactly these keys: "
    '"explanation" (clear, short explanation of the cause and fix, at most 120 words) '
    'and "fix_command" (one safe shell command the user can review and run, or an '
    'empty string if no command is needed). '
    "Prefer user-level paths like $HOME/Android/Sdk. Use pkexec or sudo only for "
    "system package manager commands. Never include secrets or API keys."
)


# ---------------------------------------------------------------------------
# Config storage (~/.config/akm-android-manager/config.json, mode 0600)
# ---------------------------------------------------------------------------

def config_dir():
    """Return the config directory path."""
    return os.path.join(os.path.expanduser("~"), ".config", "akm-android-manager")


def config_path():
    """Return the config file path."""
    return os.path.join(config_dir(), "config.json")


def _harden_permissions(path, mode):
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def load_config():
    """Load the config; return defaults when missing or unreadable."""
    defaults = {"api_key": "", "model": DEFAULT_MODEL}
    path = config_path()
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            data = json.load(fh)
    except (OSError, ValueError, TypeError):
        return defaults
    if not isinstance(data, dict):
        return defaults
    api_key = data.get("api_key", "")
    model = data.get("model", DEFAULT_MODEL)
    if not isinstance(model, str) or not model.strip():
        model = DEFAULT_MODEL
    else:
        model = model.strip()
    config = {
        "api_key": api_key.strip() if isinstance(api_key, str) else "",
        "model": model,
    }
    # Re-tighten permissions if the file was created more openly.
    try:
        if stat.S_IMODE(os.stat(path).st_mode) != 0o600:
            _harden_permissions(path, 0o600)
    except OSError:
        pass
    return config


def save_config(config):
    """Write the config atomically with 0600 file and 0700 dir permissions."""
    current = load_config()
    api_key = config.get("api_key", current.get("api_key", ""))
    model = config.get("model", current.get("model", DEFAULT_MODEL))
    if not isinstance(api_key, str):
        api_key = ""
    if not isinstance(model, str) or not model.strip():
        model = DEFAULT_MODEL
    clean = {"api_key": api_key.strip(), "model": model.strip()}

    directory = config_dir()
    os.makedirs(directory, mode=0o700, exist_ok=True)
    _harden_permissions(directory, 0o700)

    path = config_path()
    tmp_path = path + ".tmp"
    try:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
    except OSError:
        pass
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(clean, fh, indent=2)
            fh.write("\n")
        _harden_permissions(tmp_path, 0o600)
        os.replace(tmp_path, path)
        _harden_permissions(path, 0o600)
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        raise
    return clean


def clear_config():
    """Delete the stored config file."""
    try:
        os.remove(config_path())
        return True
    except OSError:
        return False


def get_api_key():
    """Return the saved Groq API key ('' when unset)."""
    return load_config().get("api_key", "")


def has_api_key():
    """Return True when a saved API key exists."""
    return bool(get_api_key())


def set_api_key(api_key):
    """Validate and save a Groq API key (must start with gsk_)."""
    if not isinstance(api_key, str):
        raise ValueError("API key must be text.")
    key = api_key.strip()
    if not key:
        raise ValueError("API key cannot be empty.")
    if not key.startswith(KEY_PREFIX):
        raise ValueError("Groq API keys start with 'gsk_'.")
    return save_config({"api_key": key})["api_key"]


def get_model():
    """Return the selected Groq model."""
    return load_config().get("model", DEFAULT_MODEL)


def set_model(model):
    """Save the selected Groq model."""
    if not isinstance(model, str) or not model.strip():
        raise ValueError("Model cannot be empty.")
    model = model.strip()
    save_config({"model": model})
    return model


def masked_key(api_key=None):
    """Return a masked key for display (never the full key)."""
    key = (api_key if api_key is not None else get_api_key()).strip()
    if not key:
        return ""
    if len(key) <= 8:
        return "•" * len(key)
    return key[:4] + "•" * 8 + key[-4:]


def _sanitize(text, api_key=""):
    """Remove the API key from any text before showing or returning it."""
    text = str(text or "")
    if api_key:
        text = text.replace(api_key, "[redacted]")
    return text


# ---------------------------------------------------------------------------
# Groq HTTP helpers
# ---------------------------------------------------------------------------

def _request_json(method, url, api_key, payload=None, timeout=DEFAULT_TIMEOUT):
    """Call a Groq endpoint; return (status, data, error_message)."""
    headers = {
        "Authorization": "Bearer " + api_key,
        "Accept": "application/json",
        "User-Agent": USER_AGENT,
    }
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
            status = getattr(response, "status", 200)
            try:
                parsed = json.loads(raw) if raw.strip() else {}
            except ValueError:
                parsed = {}
            return status, parsed, ""
    except urllib.error.HTTPError as exc:
        status = exc.code
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        message = ""
        try:
            parsed_body = json.loads(body)
            if isinstance(parsed_body, dict):
                err = parsed_body.get("error")
                if isinstance(err, dict):
                    message = str(err.get("message") or "")
                elif err:
                    message = str(err)
        except (ValueError, TypeError):
            message = body.strip()[:300]
        message = _sanitize(message, api_key)
        if status in (401, 403):
            message = "API key was rejected. Check the key or create a new one at console.groq.com."
        elif not message:
            message = "Groq API error (HTTP %s)." % status
        return status, None, message
    except urllib.error.URLError as exc:
        return 0, None, "Network error: %s" % _sanitize(getattr(exc, "reason", exc), api_key)
    except (TimeoutError, OSError) as exc:
        return 0, None, "Network error: %s" % _sanitize(exc, api_key)


def test_api_key(api_key=None, timeout=20):
    """Test a Groq API key against https://api.groq.com (GET /models).

    Returns {'ok', 'status', 'message', 'models'}.
    """
    key = (api_key if api_key is not None else get_api_key()).strip()
    result = {"ok": False, "status": 0, "message": "", "models": []}
    if not key:
        result["message"] = "No API key entered. Get a free key from console.groq.com."
        return result
    if not key.startswith(KEY_PREFIX):
        result["message"] = "Groq API keys start with 'gsk_'."
        return result

    status, data, error = _request_json("GET", GROQ_API_BASE + "/models", key, timeout=timeout)
    result["status"] = status
    if status == 200 and isinstance(data, dict):
        models = []
        for entry in data.get("data", []) or []:
            if isinstance(entry, dict) and entry.get("id"):
                models.append(str(entry["id"]))
        result.update({"ok": True, "message": "API key is valid.", "models": models})
        return result
    result["message"] = error or "Key test failed (HTTP %s)." % status
    return result


# ---------------------------------------------------------------------------
# Diagnostics context
# ---------------------------------------------------------------------------

def get_terminal_tail(terminal_output=None, max_lines=DEFAULT_TERMINAL_LINES):
    """Return the last N terminal lines as a list of strings."""
    if terminal_output is None:
        return []
    if isinstance(terminal_output, str):
        lines = terminal_output.splitlines()
    else:
        lines = []
        for item in terminal_output:
            lines.extend(str(item).splitlines())
    if max_lines <= 0:
        return lines
    return lines[-max_lines:]


def build_diagnostics(terminal_output=None, max_lines=DEFAULT_TERMINAL_LINES, include_status=True):
    """Build the diagnostic JSON context attached to every Groq request."""
    status = sd.get_status() if include_status else {}
    paths = status.get("paths", {})

    def _tool(name):
        info = status.get(name, {}) or {}
        return {
            "installed": bool(info.get("installed")),
            "version": info.get("version"),
            "path": info.get("path"),
        }

    diagnostics = {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "os": status.get("os", {}),
        "android_home": sd.get_android_home(),
        "env": {
            "ANDROID_HOME": os.environ.get("ANDROID_HOME", ""),
            "ANDROID_SDK_ROOT": os.environ.get("ANDROID_SDK_ROOT", ""),
            "JAVA_HOME": os.environ.get("JAVA_HOME", ""),
            "PATH": os.environ.get("PATH", ""),
        },
        "java_home_detected": sd.get_java_home(),
        "paths": {
            "android_home_set": bool(paths.get("android_home_set")),
            "path_ok": bool(paths.get("path_ok")),
            "in_path": paths.get("in_path", {}),
        },
        "shell_profiles": status.get("shell_profiles", {}),
        "tools": {
            "java": _tool("java"),
            "vscode": _tool("vscode"),
            "sdkmanager": _tool("sdkmanager"),
            "adb": _tool("adb"),
        },
        "terminal_tail": get_terminal_tail(terminal_output, max_lines),
    }
    return diagnostics


# ---------------------------------------------------------------------------
# Chat analysis
# ---------------------------------------------------------------------------

def _strip_code_fences(text):
    text = (text or "").strip()
    if not text.startswith("```"):
        return text
    lines = text.splitlines()
    if lines and lines[0].startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].strip().startswith("```"):
        lines = lines[:-1]
    return "\n".join(lines).strip()


def _is_fake_app_command(command):
    """Return True when a command calls the non-existent 'akm' CLI."""
    text = str(command or "")
    return bool(re.search(r"(^|[;&|]\s*|\$\()akm(\s|$)", text))


def _parse_structured_reply(content):
    """Parse the model reply into {'explanation', 'fix_command'}."""
    text = _strip_code_fences(content)
    parsed = None
    try:
        parsed = json.loads(text)
    except (ValueError, TypeError):
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            try:
                parsed = json.loads(text[start:end + 1])
            except (ValueError, TypeError):
                parsed = None

    if isinstance(parsed, dict):
        explanation = parsed.get("explanation", "")
        fix_command = parsed.get("fix_command", "")
        if isinstance(explanation, dict):
            explanation = json.dumps(explanation)
        if isinstance(fix_command, list):
            fix_command = " && ".join(str(part) for part in fix_command if str(part).strip())
        explanation = _strip_code_fences(str(explanation or "")).strip()
        fix_command = _strip_code_fences(str(fix_command or "")).strip()
        # Remove a leading shell prompt or dollar sign if the model adds one.
        if fix_command.startswith("$ "):
            fix_command = fix_command[2:].strip()
        # Reject invented app commands (the app has no CLI).
        if _is_fake_app_command(fix_command):
            fix_command = ""
            note = ("This app has no 'akm' command. Use the app buttons instead "
                    "(Install & Edit, Fix (Doctor), Uninstall).")
            if note not in explanation:
                explanation = (explanation + "\n" + note).strip()
        return {"explanation": explanation, "fix_command": fix_command}

    # Non-JSON reply: keep the text as the explanation, no command.
    return {"explanation": text, "fix_command": ""}


def analyze(question, terminal_output=None, api_key=None, model=None,
            history=None, diagnostics=None, timeout=DEFAULT_TIMEOUT):
    """Ask Groq for an explanation and a fix command.

    Returns {'ok', 'explanation', 'fix_command', 'model', 'error'}.
    The fix command is only suggested; the caller must ask the user to
    confirm before running it.
    """
    key = (api_key if api_key is not None else get_api_key()).strip()
    chosen_model = (model or "").strip() or get_model()
    result = {"ok": False, "explanation": "", "fix_command": "",
              "model": chosen_model, "error": ""}

    if not key:
        result["error"] = "No Groq API key saved. Add your key in the AKM AI Assistant tab."
        result["explanation"] = result["error"]
        return result
    if not key.startswith(KEY_PREFIX):
        result["error"] = "Groq API keys start with 'gsk_'."
        result["explanation"] = result["error"]
        return result

    question = str(question or "").strip() or "Analyze the terminal error and suggest a fix."
    if diagnostics is None:
        diagnostics = build_diagnostics(terminal_output)

    user_message = (
        "Question: %s\n\n"
        "Diagnostics (JSON):\n%s\n\n"
        "Return only the JSON object with 'explanation' and 'fix_command'."
    ) % (question, json.dumps(diagnostics, ensure_ascii=False))

    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    for item in history or []:
        if isinstance(item, dict) and item.get("role") in ("user", "assistant"):
            content = str(item.get("content", "")).strip()
            if content:
                messages.append({"role": item["role"], "content": content})
    messages.append({"role": "user", "content": user_message})

    payload = {
        "model": chosen_model,
        "messages": messages,
        "temperature": 0.2,
        "max_tokens": 800,
        "response_format": {"type": "json_object"},
    }

    def _is_model_error(message):
        lowered = str(message or "").lower()
        return any(hint in lowered for hint in (
            "model",
        )) and any(hint in lowered for hint in (
            "does not exist", "not found", "decommission", "no access",
            "does not have access", "not supported", "invalid",
        ))

    status, data, error = _request_json(
        "POST", GROQ_API_BASE + "/chat/completions", key, payload=payload, timeout=timeout
    )
    if (status != 200 or not isinstance(data, dict)) and _is_model_error(error):
        # Saved model is retired or not on this key: use a live model and retry once.
        replacement = choose_available_model(list_chat_models(key), preferred=None)
        if replacement and replacement != chosen_model:
            chosen_model = replacement
            result["model"] = chosen_model
            payload["model"] = chosen_model
            status, data, error = _request_json(
                "POST", GROQ_API_BASE + "/chat/completions", key,
                payload=payload, timeout=timeout,
            )
    if status != 200 or not isinstance(data, dict):
        result["error"] = _sanitize(error or "Groq request failed (HTTP %s)." % status, key)
        result["explanation"] = result["error"]
        return result

    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        result["error"] = "Groq returned no choices."
        result["explanation"] = result["error"]
        return result
    message = choices[0].get("message", {}) if isinstance(choices[0], dict) else {}
    content = message.get("content", "") if isinstance(message, dict) else ""
    if not str(content).strip():
        result["error"] = "Groq returned an empty reply."
        result["explanation"] = result["error"]
        return result

    structured = _parse_structured_reply(content)
    structured["explanation"] = _sanitize(structured["explanation"], key)
    structured["fix_command"] = _sanitize(structured["fix_command"], key)
    result.update({
        "ok": True,
        "explanation": structured["explanation"],
        "fix_command": structured["fix_command"],
    })
    return result


def analyze_error(terminal_output, context="", api_key=None, model=None,
                  history=None, timeout=DEFAULT_TIMEOUT):
    """Analyze the terminal errors with an optional extra context note."""
    question = "Analyze the terminal output below and explain how to fix the error."
    if context and str(context).strip():
        question = str(context).strip() + "\n" + question
    diagnostics = build_diagnostics(terminal_output)
    return analyze(
        question,
        terminal_output=terminal_output,
        api_key=api_key,
        model=model,
        history=history,
        diagnostics=diagnostics,
        timeout=timeout,
    )


if __name__ == "__main__":
    cfg = load_config()
    print("Config file:", config_path())
    print("API key saved:", bool(cfg["api_key"]), "(masked: %s)" % (masked_key(cfg["api_key"]) or "none"))
    print("Model:", cfg["model"])
