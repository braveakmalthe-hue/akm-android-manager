"""Tabbed Tkinter GUI for AKM Android Dev Manager.

Built-in tkinter/ttk only. Long actions run in daemon threads and their
output is streamed into a live terminal panel at the bottom of the window.
"""
from __future__ import annotations

import os
import queue
import sys
import threading
import tkinter as tk
from tkinter import messagebox, ttk

try:
    from core import akm_ai as ai
    from core import installer as ins
    from core import system_detect as sd
except ImportError:  # pragma: no cover - allows direct script use
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from core import akm_ai as ai
    from core import installer as ins
    from core import system_detect as sd


# Palette
BG = "#f4f6f9"
CARD_BG = "#ffffff"
TEXT = "#1f2933"
MUTED = "#5f6b7a"
BORDER = "#d9e2ec"
OK_COLOR = "#1b7f3b"
BAD_COLOR = "#c62828"
WARN_COLOR = "#b26a00"
HEADER_BG = "#102a43"

TERMINAL_MAX_LINES = 4000


class MainWindow(tk.Tk):
    """Main application window."""

    def __init__(self):
        super().__init__()
        self.title("AKM Android Dev Manager")
        self.geometry("1120x840")
        self.minsize(920, 660)
        self.configure(bg=BG)

        self._ui_queue = queue.Queue()
        self.terminal_lines = []
        self.ai_history = []
        self.status_var = tk.StringVar(value="Ready")

        self._setup_style()
        self._build_layout()
        self._update_ai_key_status()

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(80, self._drain_queue)
        self.after(150, self.refresh_dashboard)

    # ------------------------------------------------------------------
    # Style and layout
    # ------------------------------------------------------------------

    def _setup_style(self):
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TFrame", background=BG)
        style.configure("TLabel", background=BG, foreground=TEXT)
        style.configure("TLabelframe", background=BG)
        style.configure(
            "TLabelframe.Label", background=BG, foreground=TEXT,
            font=("TkDefaultFont", 10, "bold"),
        )
        style.configure("TNotebook", background=BG, borderwidth=0)
        style.configure("TNotebook.Tab", padding=(14, 8))
        style.configure("TCheckbutton", background=BG)
        style.configure("TRadiobutton", background=BG)
        style.configure("TButton", padding=(10, 4))

    def _build_layout(self):
        header = tk.Frame(self, bg=HEADER_BG)
        header.pack(fill="x")
        tk.Label(
            header, text="AKM Android Dev Manager", bg=HEADER_BG, fg="#ffffff",
            font=("TkDefaultFont", 16, "bold"),
        ).pack(anchor="w", padx=16, pady=(10, 0))
        tk.Label(
            header,
            text="Lightweight Android development setup for Linux (VS Code + OpenJDK + SDK tools, no Android Studio)",
            bg=HEADER_BG, fg="#bcccdc", font=("TkDefaultFont", 9),
        ).pack(anchor="w", padx=16, pady=(0, 10))

        paned = ttk.PanedWindow(self, orient="vertical")
        paned.pack(fill="both", expand=True, padx=8, pady=(8, 4))

        self.notebook = ttk.Notebook(paned)
        paned.add(self.notebook, weight=5)

        tab_specs = [
            ("Dashboard", self._build_dashboard),
            ("Install & Edit", self._build_install),
            ("Fix (Doctor)", self._build_doctor),
            ("AKM AI Assistant", self._build_ai),
            ("Uninstall", self._build_uninstall),
        ]
        for title, builder in tab_specs:
            frame = ttk.Frame(self.notebook)
            self.notebook.add(frame, text=title)
            builder(frame)

        terminal_frame = self._build_terminal(paned)
        paned.add(terminal_frame, weight=1)

        status_bar = tk.Frame(self, bg="#e8edf2")
        status_bar.pack(fill="x", side="bottom")
        tk.Label(
            status_bar, textvariable=self.status_var, bg="#e8edf2", fg=TEXT,
            anchor="w", font=("TkDefaultFont", 9), padx=10, pady=3,
        ).pack(fill="x")

    def _build_terminal(self, parent):
        frame = ttk.Frame(parent, padding=(8, 4, 8, 4))
        top = ttk.Frame(frame)
        top.pack(fill="x")
        ttk.Label(top, text="Live Terminal Output", font=("TkDefaultFont", 10, "bold")).pack(side="left")
        ttk.Button(top, text="Clear", command=self.clear_terminal).pack(side="right")

        body = ttk.Frame(frame)
        body.pack(fill="both", expand=True, pady=(4, 0))
        self.term_text = tk.Text(
            body, height=8, state="disabled", bg="#0f172a", fg="#e2e8f0",
            insertbackground="#e2e8f0", font="TkFixedFont", wrap="word",
            relief="flat", padx=8, pady=6,
        )
        scroll = ttk.Scrollbar(body, orient="vertical", command=self.term_text.yview)
        self.term_text.configure(yscrollcommand=scroll.set)
        self.term_text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        return frame

    # ------------------------------------------------------------------
    # Threading helpers (thread-safe output + UI callbacks)
    # ------------------------------------------------------------------

    def log(self, line):
        """Queue a terminal line (safe to call from any thread)."""
        self._ui_queue.put(("log", str(line)))

    def run_task(self, label, func, on_done=None, on_error=None, busy_widget=None):
        """Run func() in a daemon thread; callbacks run on the Tk main thread."""
        self._set_widget_enabled(busy_widget, False)
        self.status_var.set(label or "Working...")
        if label:
            self.log("[akm] " + label)

        def worker():
            try:
                result = func()
            except Exception as exc:  # report to UI thread
                self._ui_queue.put(("error", (label, exc, on_error, busy_widget)))
            else:
                self._ui_queue.put(("done", (label, result, on_done, busy_widget)))

        threading.Thread(target=worker, daemon=True).start()

    def _drain_queue(self):
        try:
            while True:
                kind, payload = self._ui_queue.get_nowait()
                if kind == "log":
                    self._append_terminal(payload)
                elif kind == "done":
                    label, result, on_done, widget = payload
                    self._set_widget_enabled(widget, True)
                    self.status_var.set("Ready")
                    if on_done is not None:
                        try:
                            on_done(result)
                        except Exception as exc:
                            self._append_terminal("[akm] UI error: %s" % exc)
                elif kind == "error":
                    label, exc, on_error, widget = payload
                    self._set_widget_enabled(widget, True)
                    message = str(exc) or exc.__class__.__name__
                    self._append_terminal("[akm] ERROR: %s" % message)
                    self.status_var.set("Failed")
                    if on_error is not None:
                        try:
                            on_error(exc)
                        except Exception as inner:
                            self._append_terminal("[akm] UI error: %s" % inner)
                    else:
                        messagebox.showerror("AKM Android Dev Manager", message, parent=self)
        except queue.Empty:
            pass
        except Exception as exc:  # never stop the drain loop
            try:
                self._append_terminal("[akm] UI loop error: %s" % exc)
            except Exception:
                pass
        try:
            self.after(80, self._drain_queue)
        except tk.TclError:
            pass

    @staticmethod
    def _set_widget_enabled(widget, enabled):
        if widget is None:
            return
        try:
            widget.config(state="normal" if enabled else "disabled")
        except Exception:
            pass

    def _append_terminal(self, line):
        line = str(line)
        self.terminal_lines.append(line)
        if len(self.terminal_lines) > TERMINAL_MAX_LINES:
            self.terminal_lines = self.terminal_lines[-TERMINAL_MAX_LINES:]
        try:
            self.term_text.configure(state="normal")
            self.term_text.insert("end", line + "\n")
            line_count = int(self.term_text.index("end-1c").split(".")[0])
            if line_count > TERMINAL_MAX_LINES:
                self.term_text.delete("1.0", "%d.0" % (line_count - TERMINAL_MAX_LINES + 500))
            self.term_text.see("end")
            self.term_text.configure(state="disabled")
        except tk.TclError:
            pass

    def clear_terminal(self):
        self.terminal_lines = []
        try:
            self.term_text.configure(state="normal")
            self.term_text.delete("1.0", "end")
            self.term_text.configure(state="disabled")
        except tk.TclError:
            pass

    def get_terminal_tail(self):
        """Last 40 lines of terminal output for the AI assistant."""
        return ai.get_terminal_tail(self.terminal_lines)

    def _on_close(self):
        self.destroy()

    # ------------------------------------------------------------------
    # Dashboard tab
    # ------------------------------------------------------------------

    def _build_dashboard(self, parent):
        wrap = ttk.Frame(parent, padding=12)
        wrap.pack(fill="both", expand=True)

        header = ttk.Frame(wrap)
        header.pack(fill="x", pady=(0, 8))
        ttk.Label(header, text="System Status", font=("TkDefaultFont", 14, "bold")).pack(side="left")
        self.dash_refresh_btn = ttk.Button(header, text="Refresh", command=self.refresh_dashboard)
        self.dash_refresh_btn.pack(side="right")

        grid = ttk.Frame(wrap)
        grid.pack(fill="both", expand=True)
        for col in range(4):
            grid.columnconfigure(col, weight=1, uniform="dash")
        grid.rowconfigure(0, weight=1)
        grid.rowconfigure(1, weight=1)

        self.cards = {}
        specs = [
            ("os", "Operating System"),
            ("java", "OpenJDK"),
            ("vscode", "VS Code"),
            ("sdk", "Android SDK"),
            ("emulator", "Emulator"),
            ("kvm", "KVM Acceleration"),
            ("path", "ANDROID_HOME & PATH"),
        ]
        for index, (key, title) in enumerate(specs):
            row, col = divmod(index, 4)
            card = tk.Frame(grid, bg=CARD_BG, highlightbackground=BORDER, highlightthickness=1)
            card.grid(row=row, column=col, sticky="nsew", padx=5, pady=5)
            card.grid_columnconfigure(0, weight=1)
            tk.Label(
                card, text=title.upper(), bg=CARD_BG, fg=MUTED,
                font=("TkDefaultFont", 8, "bold"), anchor="w",
            ).grid(row=0, column=0, sticky="w", padx=10, pady=(8, 2))
            badge = tk.Label(
                card, text="--", bg="#e5e7eb", fg=TEXT,
                font=("TkDefaultFont", 8, "bold"), padx=6, pady=1,
            )
            badge.grid(row=0, column=1, sticky="e", padx=10, pady=(8, 2))
            value = tk.Label(
                card, text="Checking...", bg=CARD_BG, fg=TEXT,
                font=("TkDefaultFont", 10, "bold"), anchor="w", justify="left", wraplength=220,
            )
            value.grid(row=1, column=0, columnspan=2, sticky="w", padx=10)
            detail = tk.Label(
                card, text="", bg=CARD_BG, fg=MUTED, font=("TkDefaultFont", 8),
                anchor="nw", justify="left", wraplength=230,
            )
            detail.grid(row=2, column=0, columnspan=2, sticky="new", padx=10, pady=(2, 8))
            card.grid_rowconfigure(2, weight=1)
            self.cards[key] = {"badge": badge, "value": value, "detail": detail}

    def refresh_dashboard(self):
        self.run_task(
            "Checking system status...",
            sd.get_status,
            on_done=self._apply_dashboard,
            busy_widget=self.dash_refresh_btn,
        )

    def _set_card(self, key, badge_text, badge_color, value, detail):
        card = self.cards.get(key)
        if not card:
            return
        try:
            card["badge"].config(text=badge_text, bg=badge_color, fg="#ffffff")
            card["value"].config(text=value)
            card["detail"].config(text=detail)
        except tk.TclError:
            pass

    def _apply_dashboard(self, status):
        os_info = status.get("os", {}) or {}
        java = status.get("java", {}) or {}
        vscode = status.get("vscode", {}) or {}
        sdkmanager = status.get("sdkmanager", {}) or {}
        adb = status.get("adb", {}) or {}
        emulator = status.get("emulator", {}) or {}
        kvm = status.get("kvm", {}) or {}
        paths = status.get("paths", {}) or {}
        profiles = status.get("shell_profiles", {}) or {}

        # OS
        if os_info.get("supported"):
            self._set_card(
                "os", "OK", OK_COLOR, os_info.get("pretty_name", "Linux"),
                "%s • package manager: %s" % (os_info.get("arch", "?"), os_info.get("package_manager")),
            )
        else:
            self._set_card(
                "os", "UNSUPPORTED", BAD_COLOR, os_info.get("pretty_name", "Unknown Linux"),
                "No supported package manager found (apt, dnf, pacman, zypper).",
            )

        # Java
        if java.get("installed"):
            self._set_card(
                "java", "OK", OK_COLOR, "OpenJDK %s" % (java.get("version") or ""),
                "JAVA_HOME: %s" % (java.get("java_home") or "not detected"),
            )
        else:
            self._set_card(
                "java", "MISSING", BAD_COLOR, "Java not found",
                "Install OpenJDK 17 from the Install & Edit tab.",
            )

        # VS Code
        if vscode.get("installed"):
            self._set_card(
                "vscode", "OK", OK_COLOR, "VS Code %s" % (vscode.get("version") or ""),
                vscode.get("path") or "",
            )
        else:
            self._set_card(
                "vscode", "MISSING", BAD_COLOR, "Not installed",
                "Use Full Install in the Install & Edit tab.",
            )

        # Android SDK
        if sdkmanager.get("installed"):
            adb_text = ("adb %s" % adb.get("version")) if adb.get("installed") else "adb missing"
            self._set_card(
                "sdk", "OK", OK_COLOR, "SDK ready",
                "sdkmanager %s • %s" % (sdkmanager.get("version") or "installed", adb_text),
            )
        else:
            self._set_card(
                "sdk", "MISSING", BAD_COLOR, "sdkmanager missing",
                "Install command-line tools from the Install & Edit tab.",
            )

        # Emulator
        if emulator.get("installed"):
            self._set_card(
                "emulator", "OK", OK_COLOR, "Emulator %s" % (emulator.get("version") or ""),
                emulator.get("path") or "",
            )
        else:
            self._set_card(
                "emulator", "MISSING", BAD_COLOR, "Not installed",
                "Install the emulator package in Install & Edit.",
            )

        # KVM
        if kvm.get("ok"):
            self._set_card(
                "kvm", "OK", OK_COLOR, "Enabled",
                "/dev/kvm is present and the user is in the kvm group.",
            )
        elif not kvm.get("device_exists"):
            self._set_card(
                "kvm", "UNAVAILABLE", BAD_COLOR, "No /dev/kvm",
                "Enable virtualization (VT-x / AMD-V) in BIOS.",
            )
        else:
            self._set_card(
                "kvm", "PERMISSIONS", WARN_COLOR, "kvm group needed",
                "/dev/kvm exists but the user is not in the kvm group. Use Doctor → Fix permissions.",
            )

        # PATH / shell profiles
        present_count = sum(1 for value in profiles.values() if value)
        total_profiles = len(profiles) or 3
        if paths.get("android_home_set") and paths.get("path_ok"):
            self._set_card(
                "path", "OK", OK_COLOR, "Configured",
                "ANDROID_HOME=%s • shell block in %d/%d profiles" % (
                    paths.get("android_home", ""), present_count, total_profiles,
                ),
            )
        else:
            self._set_card(
                "path", "NOT SET", WARN_COLOR, "Not configured",
                "Shell block present in %d/%d profiles. Use Doctor → Inject block." % (
                    present_count, total_profiles,
                ),
            )

    # ------------------------------------------------------------------
    # Install & Edit tab
    # ------------------------------------------------------------------

    def _make_tree(self, parent, columns, headings, widths, height=6, selectmode="browse"):
        frame = ttk.Frame(parent)
        tree = ttk.Treeview(
            frame, columns=columns, show="headings", height=height, selectmode=selectmode,
        )
        for col, heading, width in zip(columns, headings, widths):
            tree.heading(col, text=heading)
            tree.column(col, width=width, anchor="w", stretch=True)
        scroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        return frame, tree

    def _build_install(self, parent):
        outer = ttk.Frame(parent, padding=10)
        outer.pack(fill="both", expand=True)

        # Full install
        full = ttk.Labelframe(outer, text="One-Click Full Install", padding=8)
        full.pack(fill="x")
        self.var_prereqs = tk.BooleanVar(value=True)
        self.var_vscode = tk.BooleanVar(value=True)
        self.var_avd = tk.BooleanVar(value=True)
        self.var_profiles = tk.BooleanVar(value=True)
        self.var_ext_java = tk.BooleanVar(value=False)
        self.var_ext_kotlin = tk.BooleanVar(value=False)
        self.var_ext_python = tk.BooleanVar(value=False)

        options = ttk.Frame(full)
        options.pack(side="left", fill="x", expand=True)
        left = ttk.Frame(options)
        left.pack(side="left", fill="x", expand=True)
        ttk.Checkbutton(left, text="Prerequisites + OpenJDK 17", variable=self.var_prereqs).pack(anchor="w")
        ttk.Checkbutton(left, text="VS Code", variable=self.var_vscode).pack(anchor="w")
        ttk.Checkbutton(left, text="Create default AVD (akm_pixel_avd)", variable=self.var_avd).pack(anchor="w")
        ttk.Checkbutton(left, text="Update shell profiles (ANDROID_HOME / JAVA_HOME / PATH)", variable=self.var_profiles).pack(anchor="w")

        right = ttk.Frame(options)
        right.pack(side="left", fill="x", padx=(20, 0))
        ttk.Label(right, text="VS Code extensions:").pack(anchor="w")
        ttk.Checkbutton(right, text="Java (redhat.java)", variable=self.var_ext_java).pack(anchor="w")
        ttk.Checkbutton(right, text="Kotlin (fwcd.kotlin)", variable=self.var_ext_kotlin).pack(anchor="w")
        ttk.Checkbutton(right, text="Python (ms-python.python)", variable=self.var_ext_python).pack(anchor="w")

        self.full_install_btn = ttk.Button(full, text="Full Install", command=self.full_install)
        self.full_install_btn.pack(side="right", padx=(8, 0), pady=2)

        # Lower body: SDK packages (left) and AVDs (right)
        body = ttk.Frame(outer)
        body.pack(fill="both", expand=True, pady=(8, 0))
        body.columnconfigure(0, weight=3, uniform="body")
        body.columnconfigure(1, weight=2, uniform="body")
        body.rowconfigure(0, weight=1)

        # SDK packages
        pkg = ttk.Labelframe(body, text="SDK Packages", padding=8)
        pkg.grid(row=0, column=0, sticky="nsew", padx=(0, 5))
        pkg.columnconfigure(0, weight=1)
        pkg.rowconfigure(1, weight=1)
        pkg.rowconfigure(3, weight=2)

        pkg_head = ttk.Frame(pkg)
        pkg_head.grid(row=0, column=0, sticky="ew")
        ttk.Label(pkg_head, text="Installed packages", font=("TkDefaultFont", 9, "bold")).pack(side="left")
        self.pkg_refresh_btn = ttk.Button(pkg_head, text="Refresh List", command=self.refresh_packages)
        self.pkg_refresh_btn.pack(side="right")

        inst_frame, self.pkg_installed_tree = self._make_tree(
            pkg, ("path", "version", "desc"), ("Path", "Version", "Description"),
            (210, 80, 200), height=4,
        )
        inst_frame.grid(row=1, column=0, sticky="nsew", pady=(4, 6))

        ttk.Label(
            pkg, text="Available packages (platforms, build-tools, system images)",
            font=("TkDefaultFont", 9, "bold"),
        ).grid(row=2, column=0, sticky="w")
        avail_frame, self.pkg_available_tree = self._make_tree(
            pkg, ("path", "version", "desc"), ("Path", "Version", "Description"),
            (210, 80, 200), height=6, selectmode="extended",
        )
        avail_frame.grid(row=3, column=0, sticky="nsew", pady=(4, 6))

        pkg_buttons = ttk.Frame(pkg)
        pkg_buttons.grid(row=4, column=0, sticky="w")
        self.pkg_install_btn = ttk.Button(
            pkg_buttons, text="Install Selected", command=self.install_selected_packages,
        )
        self.pkg_install_btn.pack(side="left")
        self.pkg_remove_btn = ttk.Button(
            pkg_buttons, text="Remove Selected", command=self.remove_selected_packages,
        )
        self.pkg_remove_btn.pack(side="left", padx=(6, 0))

        # AVDs
        avd = ttk.Labelframe(body, text="AVDs (Virtual Devices)", padding=8)
        avd.grid(row=0, column=1, sticky="nsew", padx=(5, 0))
        avd.columnconfigure(0, weight=1)
        avd.rowconfigure(1, weight=1)

        avd_head = ttk.Frame(avd)
        avd_head.grid(row=0, column=0, sticky="ew")
        ttk.Label(avd_head, text="Installed AVDs", font=("TkDefaultFont", 9, "bold")).pack(side="left")
        self.avd_refresh_btn = ttk.Button(avd_head, text="Refresh AVDs", command=self.refresh_avds)
        self.avd_refresh_btn.pack(side="right")

        avd_frame, self.avd_tree = self._make_tree(
            avd, ("name", "target", "path"), ("Name", "Target / Image", "Path"),
            (120, 170, 180), height=7,
        )
        avd_frame.grid(row=1, column=0, sticky="nsew", pady=(4, 6))

        form = ttk.Frame(avd)
        form.grid(row=2, column=0, sticky="ew")
        form.columnconfigure(1, weight=1)
        ttk.Label(form, text="Name:").grid(row=0, column=0, sticky="w", pady=2)
        self.avd_name_var = tk.StringVar(value=ins.DEFAULT_AVD_NAME)
        ttk.Entry(form, textvariable=self.avd_name_var).grid(row=0, column=1, sticky="ew", padx=(6, 0), pady=2)
        ttk.Label(form, text="System image:").grid(row=1, column=0, sticky="w", pady=2)
        self.avd_image_var = tk.StringVar(value=ins.DEFAULT_SYSTEM_IMAGE)
        ttk.Entry(form, textvariable=self.avd_image_var).grid(row=1, column=1, sticky="ew", padx=(6, 0), pady=2)

        avd_buttons = ttk.Frame(avd)
        avd_buttons.grid(row=3, column=0, sticky="w")
        self.avd_create_btn = ttk.Button(avd_buttons, text="Create AVD", command=self.create_avd)
        self.avd_create_btn.pack(side="left")
        self.avd_delete_btn = ttk.Button(avd_buttons, text="Delete Selected AVD", command=self.delete_selected_avd)
        self.avd_delete_btn.pack(side="left", padx=(6, 0))

    def full_install(self):
        prereqs = self.var_prereqs.get()
        vscode = self.var_vscode.get()
        avd = self.var_avd.get()
        profiles = self.var_profiles.get()
        extensions = []
        if self.var_ext_java.get():
            extensions.append("redhat.java")
        if self.var_ext_kotlin.get():
            extensions.append("fwcd.kotlin")
        if self.var_ext_python.get():
            extensions.append("ms-python.python")

        def work():
            return ins.install_all(
                on_output=self.log,
                do_prereqs=prereqs,
                do_vscode=vscode,
                vscode_extensions=extensions or None,
                do_avd=avd,
                do_profiles=profiles,
            )

        self.run_task("Full install started...", work, on_done=self._full_install_done,
                      busy_widget=self.full_install_btn)

    def _full_install_done(self, summary):
        lines = [
            "Full install finished.",
            "SDK folder: %s" % summary.get("sdk_root", ""),
            "Packages: %s" % ", ".join(summary.get("packages", []) or ["(none)"]),
            "AVD: %s" % (summary.get("avd") or "(not created)"),
        ]
        if summary.get("avd_error"):
            lines.append("AVD error: %s" % summary["avd_error"])
        for line in lines:
            self.log("[akm] " + line)
        self.refresh_dashboard()
        self.refresh_packages()
        self.refresh_avds()
        messagebox.showinfo("Full Install", "\n".join(lines[:3]), parent=self)

    def refresh_packages(self):
        self.run_task(
            "Loading SDK package list...",
            ins.list_sdk_packages,
            on_done=self._populate_packages,
            busy_widget=self.pkg_refresh_btn,
        )

    @staticmethod
    def _interesting_package(path):
        if path.startswith(("platforms;", "build-tools;")):
            return True
        if path in ("platform-tools", "emulator"):
            return True
        if path.startswith("system-images;android-35;google_apis"):
            return True
        return False

    def _populate_packages(self, listing):
        self.pkg_installed_tree.delete(*self.pkg_installed_tree.get_children())
        self.pkg_available_tree.delete(*self.pkg_available_tree.get_children())
        for entry in listing.get("installed", []):
            self.pkg_installed_tree.insert(
                "", "end", iid=entry["path"],
                values=(entry["path"], entry.get("version", ""), entry.get("description", "")),
            )
        seen = set()
        for entry in sorted(listing.get("available", []), key=lambda e: e["path"]):
            path = entry["path"]
            if path in seen or not self._interesting_package(path):
                continue
            seen.add(path)
            self.pkg_available_tree.insert(
                "", "end", iid=path,
                values=(path, entry.get("version", ""), entry.get("description", "")),
            )
        self.log("[akm] SDK package list loaded (%d installed, %d available shown)." % (
            len(listing.get("installed", [])), len(seen),
        ))

    def install_selected_packages(self):
        paths = list(self.pkg_available_tree.selection())
        if not paths:
            messagebox.showinfo("SDK Packages", "Select one or more available packages first.", parent=self)
            return

        def work():
            return ins.install_sdk_packages(paths, on_output=self.log)

        self.run_task(
            "Installing selected SDK packages...", work,
            on_done=lambda packages: self._packages_changed("Installed: %s" % ", ".join(packages)),
            busy_widget=self.pkg_install_btn,
        )

    def remove_selected_packages(self):
        paths = list(self.pkg_installed_tree.selection())
        if not paths:
            messagebox.showinfo("SDK Packages", "Select one or more installed packages first.", parent=self)
            return
        if not messagebox.askyesno(
            "Remove SDK Packages", "Remove these packages?\n\n- " + "\n- ".join(paths), parent=self,
        ):
            return

        def work():
            for path in paths:
                ins.uninstall_sdk_package(path, on_output=self.log)
            return paths

        self.run_task(
            "Removing selected SDK packages...", work,
            on_done=lambda removed: self._packages_changed("Removed: %s" % ", ".join(removed)),
            busy_widget=self.pkg_remove_btn,
        )

    def _packages_changed(self, message):
        self.log("[akm] " + message)
        self.refresh_dashboard()
        self.refresh_packages()
        self.refresh_avds()

    def refresh_avds(self):
        self.run_task(
            "Loading AVD list...", ins.list_avds,
            on_done=self._populate_avds, busy_widget=self.avd_refresh_btn,
        )

    def _populate_avds(self, avds):
        self.avd_tree.delete(*self.avd_tree.get_children())
        for avd in avds:
            name = avd.get("name", "")
            target = avd.get("based_on") or avd.get("target") or ""
            self.avd_tree.insert("", "end", iid=name, values=(name, target, avd.get("path", "")))
        self.log("[akm] AVD list loaded (%d)." % len(avds))

    def create_avd(self):
        name = self.avd_name_var.get().strip()
        image = self.avd_image_var.get().strip() or ins.DEFAULT_SYSTEM_IMAGE
        if not name:
            messagebox.showwarning("Create AVD", "Enter an AVD name.", parent=self)
            return

        def work():
            return ins.create_avd(name, system_image=image, on_output=self.log)

        self.run_task(
            "Creating AVD '%s'..." % name, work,
            on_done=lambda created: self._avds_changed("AVD created: %s" % created),
            busy_widget=self.avd_create_btn,
        )

    def delete_selected_avd(self):
        selection = list(self.avd_tree.selection())
        if not selection:
            messagebox.showinfo("AVDs", "Select an AVD to delete.", parent=self)
            return
        name = selection[0]
        if not messagebox.askyesno("Delete AVD", "Delete AVD '%s'?" % name, parent=self):
            return
        self.run_task(
            "Deleting AVD '%s'..." % name,
            lambda: ins.delete_avd(name, on_output=self.log),
            on_done=lambda _r: self._avds_changed("AVD deleted: %s" % name),
            busy_widget=self.avd_delete_btn,
        )

    def _avds_changed(self, message):
        self.log("[akm] " + message)
        self.refresh_avds()
        self.refresh_dashboard()

    # ------------------------------------------------------------------
    # Fix (Doctor) tab
    # ------------------------------------------------------------------

    def _build_doctor(self, parent):
        wrap = ttk.Frame(parent, padding=12)
        wrap.pack(fill="both", expand=True)

        header = ttk.Frame(wrap)
        header.pack(fill="x", pady=(0, 4))
        ttk.Label(header, text="Doctor Mode", font=("TkDefaultFont", 14, "bold")).pack(side="left")
        self.doctor_fix_all_btn = ttk.Button(header, text="Fix All", command=self.fix_all_doctor)
        self.doctor_fix_all_btn.pack(side="right")
        self.doctor_refresh_btn = ttk.Button(header, text="Refresh Checks", command=self.refresh_doctor)
        self.doctor_refresh_btn.pack(side="right", padx=(0, 6))

        tk.Label(
            wrap,
            text="One-click repairs for SDK licenses, cmdline-tools layout, shell profiles, KVM permissions, stale AVD locks and Java.",
            bg=BG, fg=MUTED, font=("TkDefaultFont", 9), anchor="w", justify="left",
        ).pack(fill="x", pady=(0, 8))

        self.doctor_rows_frame = ttk.Frame(wrap)
        self.doctor_rows_frame.pack(fill="both", expand=True)
        tk.Label(
            self.doctor_rows_frame,
            text="Click 'Refresh Checks' to run the diagnostics.",
            bg=BG, fg=MUTED, font=("TkDefaultFont", 9),
        ).pack(anchor="w", pady=10)

    def refresh_doctor(self):
        self.run_task(
            "Running doctor checks...", ins.doctor_checks,
            on_done=self._render_doctor, busy_widget=self.doctor_refresh_btn,
        )

    def _render_doctor(self, checks):
        for child in self.doctor_rows_frame.winfo_children():
            child.destroy()
        self.doctor_checks = checks
        for check in checks:
            row = tk.Frame(
                self.doctor_rows_frame, bg=CARD_BG,
                highlightbackground=BORDER, highlightthickness=1,
            )
            row.pack(fill="x", pady=3)
            row.grid_columnconfigure(1, weight=1)

            ok = bool(check.get("ok"))
            badge = tk.Label(
                row, text="OK" if ok else "ISSUE",
                bg=OK_COLOR if ok else BAD_COLOR, fg="#ffffff",
                font=("TkDefaultFont", 8, "bold"), padx=8, pady=2, width=7,
            )
            badge.grid(row=0, column=0, rowspan=2, padx=10, pady=8, sticky="w")

            tk.Label(
                row, text=check.get("title", ""), bg=CARD_BG, fg=TEXT,
                font=("TkDefaultFont", 10, "bold"), anchor="w",
            ).grid(row=0, column=1, sticky="w", pady=(7, 0))
            tk.Label(
                row, text=check.get("detail", ""), bg=CARD_BG, fg=MUTED,
                font=("TkDefaultFont", 9), anchor="w", justify="left", wraplength=760,
            ).grid(row=1, column=1, sticky="w", pady=(0, 7))

            if not ok and check.get("fix_id"):
                fix_id = check["fix_id"]
                title = check.get("title", "")
                button = ttk.Button(
                    row, text=check.get("fix_label") or "Fix",
                    command=lambda fid=fix_id, t=title: self.fix_doctor_item(fid, t),
                )
                button.grid(row=0, column=2, rowspan=2, padx=10, pady=8, sticky="e")

        failed = sum(1 for check in checks if not check.get("ok"))
        self.log("[akm] Doctor checks: %d total, %d issue(s)." % (len(checks), failed))

    def fix_doctor_item(self, fix_id, title):
        self.run_task(
            "Fixing: %s" % title,
            lambda: ins.apply_fix(fix_id, on_output=self.log),
            on_done=lambda _result: self._after_doctor_fix(),
        )

    def fix_all_doctor(self):
        self.run_task(
            "Applying all available fixes...",
            lambda: ins.fix_all(on_output=self.log),
            on_done=self._fix_all_done,
            busy_widget=self.doctor_fix_all_btn,
        )

    def _fix_all_done(self, results):
        if not results:
            self.log("[akm] No failing checks needed a fix.")
            messagebox.showinfo("Fix All", "No failing checks needed a fix.", parent=self)
        else:
            ok_count = sum(1 for item in results if item.get("ok"))
            lines = []
            for item in results:
                lines.append("%s: %s" % (item.get("id"), "fixed" if item.get("ok") else item.get("detail")))
            for line in lines:
                self.log("[akm] " + line)
            messagebox.showinfo(
                "Fix All", "%d of %d fix(es) succeeded.\n\n%s" % (
                    ok_count, len(results), "\n".join(lines[:10]),
                ), parent=self,
            )
        self._after_doctor_fix()

    def _after_doctor_fix(self):
        self.refresh_doctor()
        self.refresh_dashboard()

    # ------------------------------------------------------------------
    # AKM AI Assistant tab
    # ------------------------------------------------------------------

    def _build_ai(self, parent):
        wrap = ttk.Frame(parent, padding=10)
        wrap.pack(fill="both", expand=True)

        # BYOK settings bar
        settings = ttk.Labelframe(wrap, text="Groq BYOK Settings", padding=8)
        settings.pack(fill="x")

        row1 = ttk.Frame(settings)
        row1.pack(fill="x")
        ttk.Label(row1, text="API Key:").pack(side="left")
        self.ai_key_var = tk.StringVar()
        self.ai_key_entry = ttk.Entry(row1, textvariable=self.ai_key_var, show="*", width=32)
        self.ai_key_entry.pack(side="left", padx=(4, 8))
        self.ai_test_btn = ttk.Button(row1, text="Test Key", command=self.test_ai_key)
        self.ai_test_btn.pack(side="left")
        self.ai_save_btn = ttk.Button(row1, text="Save Settings", command=self.save_ai_settings)
        self.ai_save_btn.pack(side="left", padx=(6, 0))
        self.ai_clear_key_btn = ttk.Button(row1, text="Clear Key", command=self.clear_ai_key)
        self.ai_clear_key_btn.pack(side="left", padx=(6, 0))
        self.ai_key_status_var = tk.StringVar(value="")
        tk.Label(
            row1, textvariable=self.ai_key_status_var, bg=BG, fg=MUTED,
            font=("TkDefaultFont", 9),
        ).pack(side="left", padx=(10, 0))

        row2 = ttk.Frame(settings)
        row2.pack(fill="x", pady=(6, 0))
        ttk.Label(row2, text="Model:").pack(side="left")
        self.ai_model_var = tk.StringVar(value=ai.get_model())
        self.ai_model_box = ttk.Combobox(
            row2, textvariable=self.ai_model_var, values=list(ai.AVAILABLE_MODELS),
            state="readonly", width=28,
        )
        self.ai_model_box.pack(side="left", padx=(4, 8))
        tk.Label(
            row2,
            text="Key stored in ~/.config/akm-android-manager/config.json (mode 0600). Nothing is sent until you click a button.",
            bg=BG, fg=MUTED, font=("TkDefaultFont", 8),
        ).pack(side="left")

        # Chat display
        chat_frame = ttk.Labelframe(wrap, text="Error Analyzer Chat", padding=8)
        chat_frame.pack(fill="both", expand=True, pady=(8, 0))
        chat_body = ttk.Frame(chat_frame)
        chat_body.pack(fill="both", expand=True)
        self.ai_chat_text = tk.Text(
            chat_body, height=8, wrap="word", state="disabled", bg=CARD_BG, fg=TEXT,
            relief="flat", highlightbackground=BORDER, highlightthickness=1,
            padx=8, pady=6, font=("TkDefaultFont", 9),
        )
        chat_scroll = ttk.Scrollbar(chat_body, orient="vertical", command=self.ai_chat_text.yview)
        self.ai_chat_text.configure(yscrollcommand=chat_scroll.set)
        self.ai_chat_text.pack(side="left", fill="both", expand=True)
        chat_scroll.pack(side="right", fill="y")

        # Question input
        question_frame = ttk.Frame(wrap)
        question_frame.pack(fill="x", pady=(8, 0))
        self.ai_question_text = tk.Text(
            question_frame, height=3, wrap="word", relief="flat",
            highlightbackground=BORDER, highlightthickness=1, padx=6, pady=4,
            font=("TkDefaultFont", 9),
        )
        self.ai_question_text.pack(side="left", fill="both", expand=True)
        self.ai_question_text.bind("<Control-Return>", self._on_question_ctrl_enter)

        ai_buttons = ttk.Frame(question_frame)
        ai_buttons.pack(side="left", padx=(6, 0), fill="y")
        self.ai_ask_btn = ttk.Button(ai_buttons, text="Ask AKM AI", command=self.ask_ai)
        self.ai_ask_btn.pack(fill="x")
        self.ai_error_btn = ttk.Button(ai_buttons, text="Analyze Last Error", command=self.analyze_last_error)
        self.ai_error_btn.pack(fill="x", pady=(4, 0))
        self.ai_clear_chat_btn = ttk.Button(ai_buttons, text="Clear Chat", command=self.clear_ai_chat)
        self.ai_clear_chat_btn.pack(fill="x", pady=(4, 0))

        # Suggested fix
        fix_frame = ttk.Labelframe(wrap, text="Suggested Fix (review it, then click Apply Fix to run it)", padding=8)
        fix_frame.pack(fill="x", pady=(8, 0))
        self.ai_fix_var = tk.StringVar(value="")
        self.ai_fix_entry = ttk.Entry(fix_frame, textvariable=self.ai_fix_var)
        self.ai_fix_entry.pack(side="left", fill="x", expand=True)
        self.ai_apply_btn = ttk.Button(
            fix_frame, text="Apply Fix", command=self.apply_ai_fix, state="disabled",
        )
        self.ai_apply_btn.pack(side="left", padx=(6, 0))

    def _update_ai_key_status(self):
        key = ai.get_api_key()
        if key:
            self.ai_key_status_var.set("Saved key: %s" % ai.masked_key(key))
        else:
            self.ai_key_status_var.set("No API key saved")

    def _ai_chat_append(self, text):
        try:
            self.ai_chat_text.configure(state="normal")
            if self.ai_chat_text.get("1.0", "end").strip():
                self.ai_chat_text.insert("end", "\n\n")
            self.ai_chat_text.insert("end", text)
            self.ai_chat_text.see("end")
            self.ai_chat_text.configure(state="disabled")
        except tk.TclError:
            pass

    def _set_ai_fix(self, command):
        command = (command or "").strip()
        self.ai_fix_var.set(command)
        try:
            self.ai_apply_btn.config(state="normal" if command else "disabled")
        except tk.TclError:
            pass

    def save_ai_settings(self):
        key_text = self.ai_key_var.get().strip()
        model = self.ai_model_var.get()
        try:
            if key_text:
                ai.set_api_key(key_text)
                self.ai_key_var.set("")
            ai.set_model(model)
        except Exception as exc:
            messagebox.showerror("AKM AI Settings", str(exc), parent=self)
            return
        self._update_ai_key_status()
        self.log("[akm] AKM AI settings saved%s." % (" (API key updated)" if key_text else ""))
        self._ai_chat_append("AKM AI settings saved. Model: %s" % ai.get_model())

    def test_ai_key(self):
        key = self.ai_key_var.get().strip() or None
        self.log("[akm] Testing Groq API key...")

        def work():
            return ai.test_api_key(key)

        self.run_task("Testing API key...", work, on_done=self._test_key_done,
                      busy_widget=self.ai_test_btn)

    def _test_key_done(self, result):
        message = result.get("message", "Key test finished.")
        if result.get("ok"):
            message += " (%d models available)" % len(result.get("models", []))
            self.log("[akm] API key test: OK")
            self._ai_chat_append("API key test: OK — %s" % result.get("message", ""))
            messagebox.showinfo("API Key Test", message, parent=self)
        else:
            self.log("[akm] API key test failed: %s" % message)
            self._ai_chat_append("API key test failed: %s" % message)
            messagebox.showwarning("API Key Test", message, parent=self)

    def clear_ai_key(self):
        if not ai.has_api_key():
            self._ai_chat_append("No API key is saved.")
            return
        if not messagebox.askyesno("Clear API Key", "Remove the saved Groq API key?", parent=self):
            return
        ai.clear_config()
        self.ai_key_var.set("")
        self.ai_model_var.set(ai.DEFAULT_MODEL)
        self._update_ai_key_status()
        self.log("[akm] Saved Groq API key removed.")
        self._ai_chat_append("Saved API key removed.")

    def _on_question_ctrl_enter(self, _event):
        self.ask_ai()
        return "break"

    def ask_ai(self):
        question = self.ai_question_text.get("1.0", "end").strip()
        if not question:
            messagebox.showinfo("AKM AI", "Type a question about your setup or an error first.", parent=self)
            return
        tail = self.get_terminal_tail()
        history = list(self.ai_history[-6:])
        model = self.ai_model_var.get()

        def work():
            return ai.analyze(
                question, terminal_output=tail, history=history, model=model,
            )

        self.run_task(
            "Asking Groq...", work,
            on_done=lambda result: self._ai_result_done(result, question),
            busy_widget=self.ai_ask_btn,
        )

    def analyze_last_error(self):
        tail = self.get_terminal_tail()
        if not tail:
            messagebox.showinfo(
                "AKM AI", "No terminal output yet. Run an install or fix first.", parent=self,
            )
            return
        question = self.ai_question_text.get("1.0", "end").strip()
        history = list(self.ai_history[-6:])
        model = self.ai_model_var.get()

        def work():
            return ai.analyze_error(tail, context=question, history=history, model=model)

        self.run_task(
            "Analyzing last terminal error...", work,
            on_done=lambda result: self._ai_result_done(
                result, question or "Analyze the last terminal error.",
            ),
            busy_widget=self.ai_error_btn,
        )

    def _ai_result_done(self, result, question):
        if not result.get("ok"):
            message = result.get("error") or "Groq request failed."
            self.log("[akm] AKM AI error: %s" % message)
            self._ai_chat_append("AKM AI error: %s" % message)
            self._set_ai_fix("")
            return

        explanation = result.get("explanation", "")
        fix_command = result.get("fix_command", "")
        text = "You: %s\nAKM AI:\n%s" % (question, explanation)
        if fix_command:
            text += "\nSuggested command:\n%s" % fix_command
        self._ai_chat_append(text)
        self._set_ai_fix(fix_command)

        self.ai_history.append({"role": "user", "content": question[:2000]})
        self.ai_history.append({"role": "assistant", "content": explanation[:3000]})
        if len(self.ai_history) > 12:
            self.ai_history = self.ai_history[-12:]

        try:
            self.ai_question_text.delete("1.0", "end")
        except tk.TclError:
            pass

    def clear_ai_chat(self):
        self.ai_history = []
        try:
            self.ai_chat_text.configure(state="normal")
            self.ai_chat_text.delete("1.0", "end")
            self.ai_chat_text.configure(state="disabled")
        except tk.TclError:
            pass
        self._set_ai_fix("")

    def apply_ai_fix(self):
        command = self.ai_fix_var.get().strip()
        if not command:
            return
        self.log("[akm] Applying AI fix command: %s" % command)

        def work():
            return ins.run_streamed(["bash", "-c", command], on_output=self.log)

        self.run_task(
            "Applying fix command...", work,
            on_done=self._apply_fix_done,
            on_error=self._apply_fix_error,
            busy_widget=self.ai_apply_btn,
        )

    def _apply_fix_done(self, result):
        code = result.get("returncode", 1)
        if code == 0:
            self.log("[akm] Fix command finished successfully.")
            self._ai_chat_append("Apply Fix: command finished successfully.")
        else:
            self.log("[akm] Fix command failed (exit %s)." % code)
            self._ai_chat_append(
                "Apply Fix: command failed (exit %s).\n%s" % (
                    code, "\n".join(self.get_terminal_tail()[-8:]),
                ),
            )
        self.refresh_dashboard()

    def _apply_fix_error(self, exc):
        message = "Apply Fix failed: %s" % exc
        self.log("[akm] " + message)
        self._ai_chat_append(message)

    # ------------------------------------------------------------------
    # Uninstall tab
    # ------------------------------------------------------------------

    def _build_uninstall(self, parent):
        wrap = ttk.Frame(parent, padding=14)
        wrap.pack(fill="both", expand=True)

        ttk.Label(wrap, text="Clean Uninstall", font=("TkDefaultFont", 14, "bold")).pack(anchor="w")
        tk.Label(
            wrap,
            text="Warning: selected items are deleted from your home folder. System packages (VS Code / OpenJDK) are removed with your package manager, which asks for your password.",
            bg=BG, fg=BAD_COLOR, font=("TkDefaultFont", 9), anchor="w", justify="left",
            wraplength=920,
        ).pack(fill="x", pady=(2, 12))

        self.var_un_sdk = tk.BooleanVar(value=True)
        self.var_un_avd = tk.BooleanVar(value=True)
        self.var_un_profiles = tk.BooleanVar(value=True)
        self.var_un_vscode = tk.BooleanVar(value=False)
        self.var_un_jdk = tk.BooleanVar(value=False)

        ttk.Checkbutton(
            wrap, text="Remove Android SDK folder ($HOME/Android/Sdk)",
            variable=self.var_un_sdk,
        ).pack(anchor="w", pady=3)
        ttk.Checkbutton(
            wrap, text="Remove ~/.android (AVDs, emulator data, adb keys)",
            variable=self.var_un_avd,
        ).pack(anchor="w", pady=3)
        ttk.Checkbutton(
            wrap, text="Remove the AKM block from ~/.bashrc, ~/.zshrc and ~/.profile",
            variable=self.var_un_profiles,
        ).pack(anchor="w", pady=3)
        ttk.Checkbutton(
            wrap, text="Uninstall VS Code (system package)",
            variable=self.var_un_vscode,
        ).pack(anchor="w", pady=3)
        ttk.Checkbutton(
            wrap, text="Uninstall OpenJDK 17 (system package)",
            variable=self.var_un_jdk,
        ).pack(anchor="w", pady=3)

        self.uninstall_btn = ttk.Button(wrap, text="Uninstall Selected", command=self.do_uninstall)
        self.uninstall_btn.pack(anchor="w", pady=(14, 0))

    def do_uninstall(self):
        options = {
            "sdk": self.var_un_sdk.get(),
            "avd": self.var_un_avd.get(),
            "profiles": self.var_un_profiles.get(),
            "vscode": self.var_un_vscode.get(),
            "jdk": self.var_un_jdk.get(),
        }
        labels = {
            "sdk": "Android SDK folder ($HOME/Android/Sdk)",
            "avd": "~/.android (AVDs, emulator data, adb keys)",
            "profiles": "AKM block in shell profiles",
            "vscode": "VS Code package",
            "jdk": "OpenJDK 17 package",
        }
        chosen = [labels[key] for key, value in options.items() if value]
        if not chosen:
            messagebox.showinfo("Uninstall", "Select at least one item to remove.", parent=self)
            return
        if not messagebox.askyesno(
            "Confirm Uninstall", "Remove these items?\n\n- " + "\n- ".join(chosen), parent=self,
        ):
            return

        def work():
            return ins.uninstall(
                on_output=self.log,
                remove_sdk=options["sdk"],
                remove_avd_home=options["avd"],
                strip_profiles=options["profiles"],
                remove_vscode=options["vscode"],
                remove_jdk=options["jdk"],
            )

        self.run_task(
            "Uninstalling selected components...", work,
            on_done=self._uninstall_done, busy_widget=self.uninstall_btn,
        )

    def _uninstall_done(self, result):
        removed = result.get("removed", [])
        self.log("[akm] Uninstall finished. Removed: %s" % (", ".join(removed) or "(nothing)"))
        for tree in (self.pkg_installed_tree, self.pkg_available_tree, self.avd_tree):
            try:
                tree.delete(*tree.get_children())
            except tk.TclError:
                pass
        self.refresh_dashboard()
        messagebox.showinfo(
            "Uninstall",
            "Uninstall finished.\nRemoved items: %d\nOpen a new terminal to apply shell changes." % len(removed),
            parent=self,
        )


def main():
    app = MainWindow()
    app.mainloop()


if __name__ == "__main__":
    main()
