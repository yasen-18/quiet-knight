# Quiet Knight

A tiny pixel knight that sits in the corner of your screen and keeps you company.
It breathes, blinks, looks around, sits down, and dozes off when you've been
quiet for a while. Now and then it takes a short walk and comes back. It never
asks for anything.

Windows 10/11 · Python 3.11+ · PySide6 · no network, no telemetry, no admin rights.

---

## Quick start

From this folder, in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

After that, **double-click `run.bat`** to start it without a console window.

Or use the single-file build if it's there: `dist\QuietKnight.exe`. See
[Building a single .exe](#building-a-single-exe).

Only one knight runs at a time. Starting it again while it's running does nothing.

### Command-line options

| Option | What it does |
|---|---|
| `--debug` | Verbose log in the console (every state change, click, drop). |
| `--fast` | Long timers run about 12× faster, so you can watch it get sleepy, rest and finish a focus session in a minute or two. |
| `--reset-position` | Ignore the saved spot and start in the bottom-right corner. |

---

## Living with it

| You do | The knight |
|---|---|
| Nothing | Breathes. Blinks. Looks around. Sits for a while. Rarely takes a short stroll and walks back home. |
| Leave it alone ~5 min | Sits down and falls asleep, with little floating `z`s. |
| Hover over it | Wakes up if it's dozing. Turns to look at the cursor. |
| Click | A small happy (or curious) hop. |
| Double-click | A bow. |
| Wiggle the mouse back and forth over it | You're petting it. Hearts. |
| Drag it | It dangles from your cursor. Let go and it falls to the floor (the top of the taskbar, or the bottom of the screen) and lands. That spot becomes its new home. |
| Step away from the PC ~10 min | It curls up to rest, wakes when you're back, and usually says hello. |
| Right-click | The menu (below). |

Only the knight's own pixels catch the mouse. Clicks on the empty space
around it go straight through to whatever is underneath.

### Menu (right-click the knight, or the tray icon)

- **Sleep / Wake**: put it to sleep yourself. Hovering won't wake it then; a click will.
- **Focus buddy ▸ 15 / 25 / 50 minutes, Stop**: it sits beside you quietly, then chimes softly and cheers when the time is up. The tray tooltip shows the minutes left.
- **Scale ▸ Small / Medium / Large**: about 64 / 96 / 128 px tall. Its feet stay where they were.
- **Quiet mode**: no walking, hopping, napping or talking. It just breathes; a click gets a tiny heart.
- **Speech bubbles**: a rare short line, every 8 to 20 minutes or so.
- **Sounds**: very soft blips. Off by default.
- **Rest when I'm away**: the curl-up-when-you're-gone behaviour.
- **Always on top**
- **Start with Windows**: adds or removes a per-user entry under `HKCU\...\Run`. No admin needed.
- **Edit lines…**: opens `lines.json` in your text editor (see below).
- **Quit**

The **tray icon** has the same menu, plus **Hide / Show knight**. Left-click the
tray icon to hide or show it quickly.

> Notification toasts (Teams, Viber, Windows…) can appear *above* the knight.
> That's deliberate: it never fights other windows to stay on top.

---

## Where things are kept

Everything lives in `%APPDATA%\QuietKnight\`:

| File | What |
|---|---|
| `settings.json` | Position, size, toggles and a few timings (see below). |
| `quietknight.log` | A small rotating log. Look here if something seems off. |

A few settings exist only in the file. **Edit them while the knight is closed**,
because it saves its own copy when it quits:

```json
"sleep_after_minutes": 5.0,
"away_after_minutes": 10.0,
"bubble_every_minutes": [8, 20],
"size_px": {"small": 64, "medium": 96, "large": 128},
"fps": 12
```

A broken or hand-mangled `settings.json` won't stop it starting. The knight
renames the bad file to `settings.bad.json` and starts with defaults. A single
bad value just falls back to its default.

If you change resolution or unplug a monitor, it moves back onto the nearest
visible screen by itself.

---

## What the knight says: `lines.json`

`lines.json` sits next to `main.py` (or next to `QuietKnight.exe`). If that
folder isn't writable, for example under `C:\Program Files`, it goes in
`%APPDATA%\QuietKnight\` instead. **Edit lines…** in the menu opens the right one.

```json
{
  "idle":         ["still here.", "take your time."],
  "morning":      ["morning. the light is soft."],
  "night":        ["it's late."],
  "wake":         ["...oh. I dozed off."],
  "welcome_back": ["welcome back."],
  "petted":       ["...thank you."],
  "focus_start":  ["I'll be quiet."],
  "focus_done":   ["well done. rest a moment."]
}
```

- `idle` lines are used most of the time.
- `morning` lines are used between 05:00 and 10:00, and `night` lines between 22:00 and 05:00.
- Changes apply the next time it speaks; no restart needed.
- Leave a category out to use the built-in lines for it.
- Lines longer than 120 characters are cut.

---

## Make a pet from any picture

Got a picture of a character you'd like on your desktop? One command turns it
into the full set of animations:

```powershell
.\.venv\Scripts\python.exe tools\make_pet_from_picture.py C:\path\to\my_character.png
```

Then restart the pet (right-click → **Quit**, then double-click `run.bat`).

What it does:

1. **Cuts out the background.** It removes white, or any plain colour touching
   the picture's edges. Only background connected to the border goes, so a
   white face inside an outline stays white. Transparent PNGs are left as they are.
2. **Shrinks it to pixel art,** 32 px tall by default, which is exactly ×2 / ×3 / ×4
   for Small / Medium / Large. It reduces the colours and adds a crisp 1 px dark
   edge wherever the outline got lost in the shrink.
3. **Animates that one pose.** It moves whole pixels to make breathing, glancing
   around, sitting, sleeping, a waddle, a hop, a twirl (double-click), dangling,
   falling and landing. The head rides on top of the body unscaled, so the face
   never gets squashed.
4. **Finds the eyes if it can** (dark spots inside a lighter face or mask) and
   makes them blink, droop while sitting and close for sleep. If it can't, the
   pet just doesn't blink.

The art goes into **`my_assets\`**, which the pet loads in place of the default
knight in `assets\`. Check `my_assets\preview.png`: every animation, frame by
frame, on a dark and a light background.

**Pictures that work best:** one character, whole body, standing, on a plain or
transparent background. Clear dark outlines help. A big drawing is fine; it
gets shrunk. **Pixel art is never resampled.** It's kept exactly as drawn, and
an export blown up ×2 to ×8 is detected and used at its true size. Busy photos
won't cut out cleanly: remove the background first in any image editor.

| Option | What it does |
|---|---|
| `--height 48` | More detail. Small and Medium then come out the same size (both ×2). |
| `--faces left` / `--faces right` | For side views: it turns around to walk and look the other way. By default (`front`) it's never mirrored, so a sword stays in the same hand. |
| `--colors 16` | Keep more colours (`0` keeps them all). Default 12. |
| `--tolerance 60` | Remove more of a noisy or off-white background. Lower it if parts of the character disappear. Default 40. |
| `--keep-background` | Don't cut anything out. |
| `--no-outline`, `--no-eyes` | Skip the dark edge or the eye detection. |
| `--neck 0.55` | Where the head ends, from the top (0–1), if the automatic guess splits the face. |
| `--out D:\somewhere` | Write somewhere other than `my_assets\`. |

**Nothing is lost.** The default knight in `assets\` is never touched.
Running the tool again (to try other options) replaces the art it made. If
`my_assets\` holds art from somewhere else, that's moved to `my_assets_backup\`
first. To go back to the default knight, delete `my_assets\`.

**Kept off GitHub:** `my_assets\` is listed in `.gitignore`, so a picture of a
character you don't own the rights to stays on your PC and is never committed.

**Using the .exe?** Write the art next to it, then restart it:

```powershell
.\.venv\Scripts\python.exe tools\make_pet_from_picture.py my_character.png --out dist\my_assets
```

---

## Adding your own art

All art is loaded from the `assets\` folder. Nothing is drawn in code, apart
from a last-resort emergency sprite if even `idle` can't be loaded.

### The animations

| Name | When it plays | Loops? |
|---|---|---|
| `idle` | Default: breathing. **Its first frame also sets the knight's size and the tray icon.** | yes |
| `blink` | Every few seconds | no |
| `look_left`, `look_right` | Glancing around, following the cursor | no |
| `sit` | Sitting down, then resting. Played backwards to stand up. | yes, from `loop_from` |
| `sleep` | Napping | yes |
| `walk` | Strolling right (mirrored for left unless you add `walk_left`) | yes |
| `react` | Clicked or petted | no |
| `drag` | Dangling from the cursor | yes |
| `fall` | Falling after you let go | yes |
| `land` | Touching down | no |
| `special` *(optional)* | Double-click | no |
| `walk_left` *(optional)* | Strolling left | yes |

**Missing animations never crash it.** Each one falls back to something sensible,
and finally to `idle`:

- `look_left` ↔ mirrored `look_right`
- `walk_left` → mirrored `walk`
- `sleep` → `sit`
- `special` → `react`
- `drag` ↔ `fall`
- everything else → `idle`

The log lists what fell back to what.

### Format 1: sprite sheet (PNG + optional JSON)

```
assets\
  idle.png      ← frames side by side (several rows are fine: read left→right, top→bottom)
  idle.json     ← optional
```

```json
{
  "frame_width": 32,
  "frame_height": 40,
  "frames": 4,
  "fps": 6,
  "loop": true
}
```

### Format 2: numbered frames

Any of these work:

```
assets\idle\0.png, 1.png, 2.png ...
assets\idle\idle_0.png, idle_1.png ...
assets\idle_0.png, idle_1.png ...          (directly in assets\)
```

Frames are sorted by number, so `10.png` comes after `9.png`. For settings, put
an `idle.json` next to the folder, or `idle\idle.json` / `idle\meta.json` inside it.

### JSON keys (all optional)

| Key | Meaning | Default |
|---|---|---|
| `frame_width` | Width of one frame in a sheet | sheet width ÷ `frames`, or square frames if `frames` isn't given |
| `frame_height` | Height of one frame in a sheet | the sheet's height |
| `frames` | How many frames to use from the sheet | as many as fit |
| `fps` | Frames per second | `6` |
| `frame_ms` | Per-frame time in milliseconds instead of `fps`. Either one number, or a list (`[120, 120, 1600]`), in which case the last value repeats for the remaining frames. | — |
| `loop` | Loop or play once | `true` for idle, sit, sleep, walk, walk_left, drag, fall |
| `loop_from` | Frame index to loop back to. Earlier frames play once as an intro (e.g. `sit`: sit down once, then loop the resting breaths). | `0` |
| `sheet` | Use a different PNG file name | `<name>.png` |
| `folder` | Use a different folder for numbered frames | `<name>\` |

### One manifest for everything: `assets\animations.json`

Instead of (or on top of) per-animation JSON files:

```json
{
  "defaults":   { "frame_width": 32, "frame_height": 40, "fps": 6 },
  "animations": {
    "walk":  { "fps": 10 },
    "react": { "frame_ms": [90, 80, 140, 80, 90, 450], "loop": false }
  }
}
```

Priority, lowest first: `defaults` → the animation's own JSON → the
`animations` entry. A later `fps` replaces an earlier `frame_ms`.

### Tips for art that looks right

- **Transparent background, feet on the bottom row of every frame.** Frames are
  aligned bottom-centre, so the knight stands on the floor whatever the frame size.
- A pixel is "the knight" (clickable) when its alpha is at least 50%. Soft shadows
  under that stay click-through.
- Scaling is always a **whole number** with nearest-neighbour sampling: ×2, ×3,
  never ×2.4. Pixels stay square and sharp on any DPI. The scale is chosen so the
  visible part of `idle` frame 0 comes out close to the Small / Medium / Large height.
- Draw at the size you'd like to see ÷ 2 or ÷ 3. The placeholder is 32×40.

### Sounds (optional)

Short, quiet `.wav` files in `assets\sounds\`:

- `react.wav` plays on a click.
- `land.wav` plays on a landing.
- `chime.wav` plays when a focus session ends.

They only play when **Sounds** is on.

### The placeholder art

`tools\make_placeholder_art.py` draws the default knight, an original round-helmed
figure with two warm eyes and a little cloak. It also makes `icon.png`, `icon.ico`
and the three sounds. Run it again to restore the defaults:

```powershell
.\.venv\Scripts\python.exe tools\make_placeholder_art.py                 # sheets + JSON into assets\
.\.venv\Scripts\python.exe tools\make_placeholder_art.py --frames        # numbered-frame folders instead
.\.venv\Scripts\python.exe tools\make_placeholder_art.py --out my_art    # somewhere else
```

### Your art with the .exe

The exe carries its own copy of `assets\`. Put a `my_assets\` folder **next to
`QuietKnight.exe`** and anything in it wins, animation by animation. The same
goes for `my_assets\` next to `main.py`. Animations you don't provide still
come from the default knight, so give the full set; the picture tool always does.

---

## Building a single .exe

```powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller
.\.venv\Scripts\pyinstaller.exe --noconfirm --onefile --windowed --name QuietKnight --icon assets\icon.ico --add-data "assets;assets" --add-data "lines.json;." main.py
```

The result is `dist\QuietKnight.exe` (about 40 MB) and needs no Python installed.

- A one-file exe unpacks itself on every launch, so it takes **4–5 seconds to
  appear**. For an instant start, swap `--onefile` for `--onedir` and run
  `dist\QuietKnight\QuietKnight.exe`; keep that whole folder together.
- Windows SmartScreen may warn about an unsigned exe you built yourself. That's
  normal: choose *More info → Run anyway*.
- **Start with Windows** points at the exe when you run the exe, and at
  `pythonw.exe main.py` when you run from source.

---

## Tests

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

There are 38 tests and they run without showing a window. They cover:

- sprite loading, fallbacks and broken files
- settings round-trips and corruption recovery
- the state machine on a fake clock: sleep and wake, drag, drop and landing,
  walking home, clicks and petting, the away rest, focus, scaling, and
  off-screen recovery
- the picture importer: white-on-white background removal, eyes, pixel art
  kept exact, backups

---

## Privacy and permissions

- No network access at all: no updates, no analytics, no crash reports.
- Writes only to `%APPDATA%\QuietKnight\`, to `lines.json` when you ask to edit
  it, and, if you turn on *Start with Windows*, to one per-user registry value
  under `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`.
- "Away" detection uses Windows' `GetLastInputInfo`, which returns how long
  since the last input and nothing else. No keys or clicks are recorded.

---

## Project layout

| File | What's in it |
|---|---|
| `main.py` | Entry point: logging, single-instance lock, DPI policy, starts everything. |
| `pet.py` | The knight window: the state machine, input, dragging and physics, the click-through mask, saving its spot. |
| `sprites.py` | Asset loading (sheets, numbered frames, manifest), fallbacks, crisp scaling and per-frame click masks. |
| `effects.py` | The overlay for speech bubbles and `z`s, hearts and sparks. It's fully click-through. |
| `settings.py` | Settings and `lines.json` I/O (safe and atomic), the *Start with Windows* registry entry. |
| `menu.py` | The right-click / tray menu. |
| `tray.py` | The tray icon. |
| `tools\make_placeholder_art.py` | Generates the placeholder knight, icons and sounds. |
| `tools\make_pet_from_picture.py` | Turns any picture into a full animation set. |
| `tests\test_core.py`, `tests\test_picture.py` | Unit tests. |
