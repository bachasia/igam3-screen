# What differs between Linux, Windows and macOS: background programs, start at boot, shortcuts, paths.
#   Linux:   systemd user services (start/stop/autostart with systemctl --user)
#   Windows: background pythonw.exe processes + shortcuts in the Startup folder (experimental)
#   macOS:   launchd user agents (launchctl) + an application bundle that opens the web panel

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

WINDOWS = sys.platform == "win32"
MACOS = sys.platform == "darwin"
LINUX = not WINDOWS and not MACOS
# Proxmox VE: Debian with the /etc/pve cluster filesystem, no desktop session and usually only the root user.
# Its services are system units started as root at boot, not user units tied to a login session.
PROXMOX = LINUX and Path("/etc/pve").is_dir()
SYSTEM_UNIT_DIR = Path("/etc/systemd/system")


def venv_python(root, windowless=False):
    if WINDOWS:
        return root / ".venv" / "Scripts" / ("pythonw.exe" if windowless else "python.exe")
    return root / ".venv" / "bin" / "python"


def runtime_dir():
    if WINDOWS:
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "igam3-screen"
    if MACOS:
        return Path.home() / "Library" / "Caches" / "igam3-screen"
    base = os.environ.get("XDG_RUNTIME_DIR", "")
    if base and Path(base).is_dir():  # desktop / logind session
        return Path(base) / "igam3-screen"
    if PROXMOX or os.getuid() == 0:  # root without a login session (Proxmox boot service)
        return Path("/run/igam3-screen")
    return Path(f"/run/user/{os.getuid()}") / "igam3-screen"


def background_kwargs():
    """subprocess.Popen arguments for a process that outlives its parent and has no console window"""
    if WINDOWS:
        return {"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def no_window_kwargs():
    """subprocess.run arguments so that a program running in the background does not flash console windows"""
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {}


def matching_processes(script, *args):
    """Running processes of `script` with all of `args` on their command line, however they were started"""
    import psutil
    script = os.path.normcase(str(script))
    found = []
    for proc in psutil.process_iter(["pid", "cmdline"]):
        cmdline = proc.info["cmdline"] or []
        if proc.info["pid"] != os.getpid() and any(os.path.normcase(part) == script for part in cmdline) \
                and all(arg in cmdline for arg in args):
            found.append(proc)
    return found


def stop_processes(procs, timeout=5):
    import psutil
    for proc in procs:
        try:
            proc.terminate()
        except psutil.NoSuchProcess:
            pass
    _, alive = psutil.wait_procs(procs, timeout=timeout)
    for proc in alive:
        proc.kill()
    return bool(procs)


# Windows has no SIGTERM for background processes: "stop" creates this file, the process watches for it
def stop_file(name):
    return runtime_dir() / f"{name}.stop"


def watch_stop_file(name, on_stop):
    path = stop_file(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)

    def wait_for_request():
        while not path.exists():
            time.sleep(0.5)
        path.unlink(missing_ok=True)
        on_stop()

    threading.Thread(target=wait_for_request, daemon=True).start()


def start_menu_dir():
    return Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "iGam3 Screen"


def startup_dir():
    return Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def create_shortcut(path, target, arguments="", workdir="", icon="", hotkey=""):
    """Windows .lnk shortcut, written by PowerShell (always present on Windows 10/11)"""
    quote = lambda text: "'" + str(text).replace("'", "''") + "'"
    path.parent.mkdir(parents=True, exist_ok=True)
    script = (f"$s = (New-Object -ComObject WScript.Shell).CreateShortcut({quote(path)}); "
              f"$s.TargetPath = {quote(target)}; $s.Arguments = {quote(arguments)}; "
              f"$s.WorkingDirectory = {quote(workdir)}; "
              + (f"$s.IconLocation = {quote(icon)}; " if icon else "")
              + (f"$s.Hotkey = {quote(hotkey)}; " if hotkey else "")
              + "$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
                   check=True, **no_window_kwargs())


class SystemdUserService:
    """Linux: systemd user unit"""

    def __init__(self, unit):
        self.unit = unit

    def _run(self, *args):
        return subprocess.run(["systemctl", "--user", *args]).returncode

    def _query(self, verb):
        result = subprocess.run(["systemctl", "--user", verb, self.unit], capture_output=True, text=True)
        return result.stdout.strip()

    def state(self):
        return self._query("is-active") or "unknown"

    def autostart(self):
        return self._query("is-enabled") == "enabled"

    def start(self):
        return self._run("start", self.unit)

    def stop(self):
        return self._run("stop", self.unit)

    def restart(self):
        return self._run("restart", self.unit)

    def set_autostart(self, on, now=False):
        return self._run("enable" if on else "disable", *(["--now"] if now else []), self.unit)


class SystemdSystemService(SystemdUserService):
    """Linux system unit, started as root at boot (Proxmox VE: no desktop session for the screen owner)"""

    def _run(self, *args):
        return subprocess.run(["systemctl", *args]).returncode

    def _query(self, verb):
        result = subprocess.run(["systemctl", verb, self.unit], capture_output=True, text=True)
        return result.stdout.strip()


class WindowsBackgroundTask:
    """Windows: pythonw.exe running a script in the background; a shortcut in the Startup folder starts it at logon"""

    def __init__(self, name, title, pythonw, script, args, workdir):
        self.name, self.title = name, title
        self.pythonw, self.script, self.args, self.workdir = pythonw, script, list(args), workdir

    @property
    def startup_shortcut(self):
        return startup_dir() / f"{self.title}.lnk"

    def _processes(self):
        return matching_processes(self.script, *self.args)

    def state(self):
        return "active" if self._processes() else "inactive"

    def autostart(self):
        return self.startup_shortcut.exists()

    def start(self):
        if self._processes():
            return 0
        stop_file(self.name).unlink(missing_ok=True)
        subprocess.Popen([str(self.pythonw), str(self.script), *self.args], cwd=self.workdir,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         close_fds=True, **background_kwargs())
        return 0

    def stop(self, timeout=15):
        import psutil
        procs = self._processes()
        if procs:
            stop_file(self.name).parent.mkdir(parents=True, exist_ok=True)
            stop_file(self.name).touch()  # the process turns the screen off and exits by itself
            _, alive = psutil.wait_procs(procs, timeout=timeout)
            for proc in alive:
                proc.kill()
        stop_file(self.name).unlink(missing_ok=True)
        return 0

    def restart(self):
        self.stop()
        return self.start()

    def set_autostart(self, on, now=False):
        if on:
            create_shortcut(self.startup_shortcut, self.pythonw,
                            " ".join([f'"{self.script}"', *self.args]), self.workdir)
        else:
            self.startup_shortcut.unlink(missing_ok=True)
        if now:
            return self.start() if on else self.stop()
        return 0


class LaunchAgent:
    """macOS: launchd agent of the logged-in user. Starts at login when its plist is in ~/Library/LaunchAgents;
    started by hand without autostart, the plist lives in the runtime folder and is forgotten at logout"""

    def __init__(self, label, command, workdir, log, stop_timeout=15):
        self.label, self.command, self.workdir, self.log = label, [str(c) for c in command], str(workdir), Path(log)
        self.stop_timeout = stop_timeout
        self.domain = f"gui/{os.getuid()}"
        self.target = f"{self.domain}/{label}"
        self.login_plist = Path.home() / "Library" / "LaunchAgents" / f"{label}.plist"
        self.session_plist = runtime_dir() / f"{label}.plist"

    def _launchctl(self, *args):
        return subprocess.run(["launchctl", *args], capture_output=True, text=True)

    def _write(self, path):
        import plistlib
        path.parent.mkdir(parents=True, exist_ok=True)
        self.log.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "wb") as f:
            plistlib.dump({
                "Label": self.label,
                "ProgramArguments": self.command,
                "WorkingDirectory": self.workdir,
                "EnvironmentVariables": {"PYTHONUNBUFFERED": "1"},
                "RunAtLoad": True,
                # Keep retrying: the screen may be plugged in later, or re-enumerate after a reset or a sleep
                "KeepAlive": True,
                "ThrottleInterval": 5,
                "ExitTimeOut": self.stop_timeout,  # on SIGTERM the screen is turned off and the serial queue flushed
                "StandardOutPath": str(self.log),
                "StandardErrorPath": str(self.log),
            }, f)

    def _loaded(self):
        return self._launchctl("print", self.target).returncode == 0

    def state(self):
        result = self._launchctl("print", self.target)
        if result.returncode != 0:
            return "inactive"
        return "active" if "state = running" in result.stdout else "activating"  # loaded: launchd restarts it

    def autostart(self):
        return self.login_plist.is_file()

    def start(self):
        if self._loaded():
            return self._launchctl("kickstart", self.target).returncode
        plist = self.login_plist if self.autostart() else self.session_plist
        self._write(plist)  # always: the install folder or the Python of the command may have changed
        result = self._launchctl("bootstrap", self.domain, str(plist))
        if result.returncode != 0:
            print(result.stderr.strip(), file=sys.stderr)
        return result.returncode

    def stop(self):
        self._launchctl("bootout", self.target)
        deadline = time.monotonic() + self.stop_timeout + 5
        while self._loaded() and time.monotonic() < deadline:  # bootout returns before the program has exited
            time.sleep(0.2)
        return 0

    def restart(self):
        self.stop()
        return self.start()

    def set_autostart(self, on, now=False):
        if on:
            self._write(self.login_plist)
        else:
            self.login_plist.unlink(missing_ok=True)
        if now:
            return self.start() if on else self.stop()
        return 0


def create_macos_app(path, name, bundle_id, command, icon_png, version):
    """Application bundle whose only job is to run `command` (double-click, Spotlight, Launchpad, Dock)"""
    import plistlib
    import shlex
    import shutil
    import tempfile
    contents = path / "Contents"
    shutil.rmtree(path, ignore_errors=True)
    (contents / "MacOS").mkdir(parents=True)
    (contents / "Resources").mkdir()
    launcher = contents / "MacOS" / "launcher"
    launcher.write_text("#!/bin/bash\nexec " + " ".join(shlex.quote(str(c)) for c in command) + "\n", encoding="utf8")
    launcher.chmod(0o755)
    info = {"CFBundleName": name, "CFBundleDisplayName": name, "CFBundleIdentifier": bundle_id,
            "CFBundleExecutable": "launcher", "CFBundlePackageType": "APPL", "CFBundleShortVersionString": version,
            "CFBundleVersion": version, "LSUIElement": True, "LSMinimumSystemVersion": "12.0"}
    with tempfile.TemporaryDirectory() as tmp:  # .icns from the PNG icon, with the tools every Mac has
        iconset = Path(tmp) / "icon.iconset"
        iconset.mkdir()
        sizes = [(16, 1), (16, 2), (32, 1), (32, 2), (128, 1), (128, 2), (256, 1), (256, 2), (512, 1)]
        made = all(subprocess.run(["sips", "-z", str(size * scale), str(size * scale), str(icon_png), "--out",
                                   str(iconset / f"icon_{size}x{size}{'@2x' if scale == 2 else ''}.png")],
                                  capture_output=True).returncode == 0 for size, scale in sizes)
        if made and subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(contents / "Resources" / "icon.icns")],
                                   capture_output=True).returncode == 0:
            info["CFBundleIconFile"] = "icon"
    with open(contents / "Info.plist", "wb") as f:
        plistlib.dump(info, f)
