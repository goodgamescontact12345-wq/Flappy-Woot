# Woot Flappy

Flappy Bird, flown with key depth. Your keyboard reports how far a key is pushed
down, and that is the bird's height: **hold deeper to fly higher, ease off to
sink**.

```
python flappy.py
```

## Playing

- hold **S** (or **D** or **F**) to climb, ease off to drop
- fly through the gaps between the pipes
- touch a pipe or the ground and the run is over — no shields, no rescue
- **space** pauses and resumes
- **esc** quits (a normal press); Ctrl+C also works

Starting: press a key on the title screen and a short **GET READY** shows up
while the bird waits for you, then it flies. After a crash, pressing starts the
next run the same way, so you never begin a run mid-fall.

## Difficulty: the number row

Press **1** through **9** and **0**. **1 is very easy** — a huge opening, slow
pipes and a relaxed pace. Closer to 0 it gets tighter and faster, and **0** is
brutal. The ten number keys on the keyboard light up as a green-to-red scale,
with the one you picked lit brightest.

| key | gap (rows) | speed | pipe spacing |
| --- | --- | --- | --- |
| 1 | ~10 | 9 | 22 |
| 5 | ~7.5 | 13 | 18 |
| 0 | ~4 | 18 | 14 |

The gap tightens further the longer you survive. Each difficulty keeps its own
best score in `.best-scores`, so an easy run can't spoil your hard-mode record.

The score screen after a crash shows the same 1-0 scale, so you can pick a
difficulty there: press a number and you fly that level straight away, or press
S/D/F to replay the one you had. Mid-run a change keeps you flying and shapes
the pipes ahead, so picking a difficulty never restarts, kills or freezes your
game.

| flag | what it does |
| --- | --- |
| `--sim` | autopilot demo, no keyboard needed |
| `--level 1..10` | start on a difficulty (10 = key `0`) |
| `--no-rgb` | leave the keyboard lights alone |
| `--mute` | no sound |
| `--fps 120` | render faster (default 60) |
| `--smooth 20` | bird follows your finger faster (default 14, lower = calmer) |

Run it in Windows Terminal, PowerShell or cmd — from Git Bash (mintty) key
presses get echoed as text over the screen.

## Under the hood

`wooting.py` wraps the two official Wooting SDKs with `ctypes`:

- **Analog SDK** (`vendor/wooting_analog_sdk_dist.dll`, v0.9.1) — reads each key
  from 0.0 (released) to 1.0 (bottomed out) using HID keycodes. That value is the
  bird's target height, and the number-row keys and space are read the same way.
- **RGB SDK** (`vendor/wooting-rgb-sdk64.dll`, v1.8.0) — the number row shows the
  green-to-red difficulty scale with your choice lit bright, the board glows with
  your altitude, and everything flashes red when you crash.

Both are MPL-2.0, © Wooting Technologies B.V.
