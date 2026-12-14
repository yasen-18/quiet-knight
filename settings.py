"""Settings, file locations, the editable lines file, and "Start with Windows".

Everything here is fail-safe: a missing, unreadable or hand-mangled file
never raises. The worst case is "use the defaults" (and keep a backup of the
broken file so nothing the user wrote is silently lost).
"""
from __future__ import annotations

import json
import logging
import os
import sys
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

log = logging.getLogger(__name__)

APP_NAME = "QuietKnight"
SIZE_PRESETS = {"small": 64, "medium": 96, "large": 128}  # ~character height, px


# --------------------------------------------------------------------------
# Locations
# --------------------------------------------------------------------------
def config_dir() -> Path:
    """%APPDATA%\\QuietKnight (override with QUIET_KNIGHT_HOME, used by tests)."""
    override = os.environ.get("QUIET_KNIGHT_HOME")
    if override:
        return Path(override)
    base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(base) / APP_NAME


def settings_path() -> Path:
    return config_dir() / "settings.json"


def app_dir() -> Path:
    """Folder the user sees: next to the .exe when frozen, else next to main.py."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def bundle_dir() -> Path:
    """Where PyInstaller unpacked bundled data (same as app_dir when not frozen)."""
    return Path(getattr(sys, "_MEIPASS", app_dir()))


def _unique(paths: list[Path]) -> list[Path]:
    out: list[Path] = []
    for p in paths:
        if p not in out:
            out.append(p)
    return out


def asset_dirs() -> list[Path]:
    """Art folders, most specific first; each animation comes from the first
    folder that has it.

    my_assets/ is your own art (tools/make_pet_from_picture.py writes there,
    and git ignores it), so it wins over assets/, the default knight. Next to
    the .exe, both also win over the art bundled inside it.
    """
    candidates = [app_dir() / "my_assets", app_dir() / "assets", bundle_dir() / "assets"]
    return [d for d in _unique(candidates) if d.is_dir()]


def _can_write(folder: Path) -> bool:
    """Really try to create a file. On Windows os.access(dir, W_OK) only looks
    at the read-only attribute (ignored for folders), so it says yes even for
    C:\\Program Files, where a normal user can't write."""
    probe = folder / f".qk-write-test-{os.getpid()}"
    try:
        probe.write_bytes(b"")
        probe.unlink()
        return True
    except OSError:
        return False


def lines_path() -> Path:
    """The lines.json the user should edit: next to the app if it's there or
    that folder is writable, else in the settings folder."""
    beside = app_dir() / "lines.json"
    if beside.exists() or _can_write(app_dir()):
        return beside
    return config_dir() / "lines.json"


# --------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------
@dataclass
class Settings:
    # Where the knight stands: the point under its feet (global, logical px).
    foot_x: int | None = None
    foot_y: int | None = None
    size: str = "medium"
    size_px: dict = field(default_factory=lambda: dict(SIZE_PRESETS))
    always_on_top: bool = True
    start_with_windows: bool = False
    quiet_mode: bool = False
    speech_bubbles: bool = True
    sounds: bool = False
    rest_when_away: bool = True
    sleep_after_minutes: float = 5.0
    away_after_minutes: float = 10.0
    bubble_every_minutes: list = field(default_factory=lambda: [8, 20])
    fps: int = 12

    @classmethod
    def from_dict(cls, raw: dict) -> "Settings":
        """Build from untrusted JSON: unknown keys are ignored, bad values
        fall back to their defaults one by one."""
        s = cls()
        for f in fields(cls):
            if f.name not in raw:
                continue
            value, default = raw[f.name], getattr(s, f.name)
            try:
                setattr(s, f.name, _coerce(f.name, value, default))
            except (TypeError, ValueError):
                log.warning("settings: ignoring bad value for %s: %r", f.name, value)
        s._clamp()
        return s

    def _clamp(self) -> None:
        if self.size not in self.size_px:
            self.size = "medium" if "medium" in self.size_px else next(iter(self.size_px), "medium")
        self.sleep_after_minutes = min(max(self.sleep_after_minutes, 0.05), 24 * 60)
        self.away_after_minutes = min(max(self.away_after_minutes, 0.5), 24 * 60)
        lo, hi = self.bubble_every_minutes
        lo = min(max(float(lo), 0.2), 600.0)
        self.bubble_every_minutes = [lo, min(max(float(hi), lo), 600.0)]
        self.fps = int(min(max(self.fps, 4), 30))


def _coerce(name: str, value, default):
    if name in ("foot_x", "foot_y"):
        return None if value is None else int(value)
    if name == "size_px":
        if not isinstance(value, dict):
            raise TypeError
        merged = dict(SIZE_PRESETS)
        for k, v in value.items():
            if isinstance(k, str) and isinstance(v, (int, float)) and 16 <= v <= 1024:
                merged[k] = int(v)
        return merged
    if name == "bubble_every_minutes":
        if not (isinstance(value, list) and len(value) == 2):
            raise TypeError
        return [float(value[0]), float(value[1])]
    if isinstance(default, bool):
        if not isinstance(value, bool):
            raise TypeError
        return value
    if isinstance(default, int):
        return int(value)
    if isinstance(default, float):
        return float(value)
    if isinstance(default, str):
        if not isinstance(value, str):
            raise TypeError
        return value
    return value


def load() -> Settings:
    path = settings_path()
    try:
        if not path.exists():
            return Settings()
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("top level is not a JSON object")
        return Settings.from_dict(raw)
    except Exception as exc:  # noqa: BLE001 - any broken file means "defaults"
        log.warning("settings: could not read %s (%s); using defaults", path, exc)
        _keep_backup(path)
        return Settings()


def _keep_backup(path: Path) -> None:
    try:
        if path.exists():
            os.replace(path, path.with_suffix(".bad.json"))
    except OSError:
        pass


def save(s: Settings) -> bool:
    """Atomic write: a crash mid-save can never leave a half-written file."""
    path = settings_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(s), indent=2), encoding="utf-8")
        os.replace(tmp, path)
        return True
    except OSError as exc:
        log.warning("settings: could not save %s (%s)", path, exc)
        return False


# --------------------------------------------------------------------------
# Lines for the speech bubbles
# --------------------------------------------------------------------------
DEFAULT_LINES: dict[str, list[str]] = {
    "idle": [
        "still here.",
        "take your time.",
        "I'll keep watch.",
        "quiet is good, sometimes.",
        "one thing at a time.",
        "you're doing fine.",
        "the road can wait.",
        "my armor is a little cold.",
        "I like this corner.",
        "it's alright to rest.",
        "small steps still count.",
        "drink some water, maybe.",
        "...hm.",
        "I wonder where the others went.",
        "the wind sounds far away.",
    ],
    "morning": ["morning. the light is soft.", "a new day. slowly, now."],
    "night": ["it's late.", "the stars are out, probably.", "don't stay up too long."],
    "wake": ["...oh. I dozed off.", "mm. still here."],
    "welcome_back": ["welcome back.", "oh, you're back.", "I kept your place."],
    "petted": ["...thank you.", "that's nice.", "hm. hm."],
    "focus_start": ["I'll be quiet.", "go on. I'm here."],
    "focus_done": ["well done. rest a moment.", "time's up. that was good work."],
}


def load_lines() -> dict[str, list[str]]:
    """Read lines.json (user copy first, then the bundled one), merged over
    the built-in defaults. Any bad category or line is simply skipped."""
    lines = {k: list(v) for k, v in DEFAULT_LINES.items()}
    for path in _unique([lines_path(), config_dir() / "lines.json", bundle_dir() / "lines.json"]):
        try:
            if not path.is_file():
                continue
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("top level is not a JSON object")
            for key, value in raw.items():
                if key.startswith("_") or not isinstance(value, list):
                    continue
                clean = [v.strip()[:120] for v in value if isinstance(v, str) and v.strip()]
                if clean:
                    lines[key] = clean
            return lines
        except Exception as exc:  # noqa: BLE001
            log.warning("lines: could not read %s (%s); using built-in lines", path, exc)
    return lines


# --------------------------------------------------------------------------
# Start with Windows (per-user Run key: no admin rights needed)
# --------------------------------------------------------------------------
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def launch_command() -> str:
    """The command Windows should run at sign-in."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")  # no console window at sign-in
    if pythonw.exists():
        exe = pythonw
    return f'"{exe}" "{Path(__file__).resolve().with_name("main.py")}"'


def autostart_enabled() -> bool:
    if sys.platform != "win32":
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, APP_NAME)
            return True
    except OSError:
        return False


def set_autostart(enabled: bool) -> bool:
    """Add/remove our entry under HKCU\\...\\Run. Returns True on success."""
    if sys.platform != "win32":
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, launch_command())
            else:
                try:
                    winreg.DeleteValue(key, APP_NAME)
                except FileNotFoundError:
                    pass
        return True
    except OSError as exc:
        log.warning("autostart: could not update the registry (%s)", exc)
        return False
