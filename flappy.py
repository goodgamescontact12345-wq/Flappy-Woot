#!/usr/bin/env python3
"""WOOT FLAPPY - Flappy Bird, flown with key depth.

Your Wooting reports how far a key is pushed down, 0.0 to 1.0. That value is
the bird's height: hold deeper to fly higher, ease off to sink.

Difficulty: the number row, 1 (very easy) through 0 (brutal). The closer to 0,
the tighter and faster the pipes, and the number keys glow green to red.

Run:  python flappy.py
      python flappy.py --sim       (autopilot demo)
      python flappy.py --level 4   (start on difficulty 4)
"""

import argparse
import ctypes
import json
import math
import os
import random
import re
import sys
import time

from wooting import KEY_D, KEY_ESC, KEY_F, KEY_S, Keyboard, WootingError

# frozen (one-file exe): keep scores next to the .exe, not in the temp unpack dir
if getattr(sys, "frozen", False):
    HERE = os.path.dirname(os.path.abspath(sys.executable))
else:
    HERE = os.path.dirname(os.path.abspath(__file__))
BEST_FILE = os.path.join(HERE, ".best-scores")

FIELD_W = 62
FIELD_H = 20
GROUND_ROW = FIELD_H - 1
PLAYER_COL = 8
BIRD_R = 0.022
PIPE_HALF_W = 2.0
FIRST_PIPE = 40.0
READY_TIME = 1.1
FRAME_LINES = 25

# number row: "1".."9", "0"
NUMBER_KEYS = (0x1E, 0x1F, 0x20, 0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27)
SPACE = 0x2C

# analog keys never sit perfectly still, so a button counts as down only above
# PRESS and as up only below RELEASE - that gap stops a half-pressed key from
# firing every frame
KEY_PRESS = 0.55
KEY_RELEASE = 0.30
LEVEL_COOLDOWN = 0.25

RESET = "\x1b[0m"
BOLD = "\x1b[1m"

CYAN = (110, 230, 255)
WHITE = (240, 245, 255)
GOLD = (255, 205, 70)
RED = (255, 85, 95)
GREY = (125, 132, 148)
PIPE = (58, 200, 112)
PIPE_EDGE = (140, 250, 165)
DIRT = (118, 92, 66)
GREEN = (80, 235, 130)
AMBER = (255, 215, 70)
RULE = (44, 48, 62)


def fg(c):
    return f"\x1b[38;2;{c[0]};{c[1]};{c[2]}m"


def mix(a, b, t):
    t = 0.0 if t < 0 else 1.0 if t > 1 else t
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def level_colour(index):
    """green on 1, through amber, to red on 0."""
    t = max(0.0, min(1.0, index / 9.0))
    if t < 0.5:
        return mix(GREEN, AMBER, t / 0.5)
    return mix(AMBER, RED, (t - 0.5) / 0.5)


def level_label(index):
    return str((index + 1) % 10)


def level_params(index):
    """0 = key 1 = very easy, 9 = key 0 = brutal."""
    t = max(0.0, min(1.0, index / 9.0))
    return {
        "gap": 0.255 - 0.150 * t,       # half-height of the opening at the start
        "gap_min": 0.190 - 0.095 * t,   # ... and once it has tightened up
        "narrow": 0.0006 + 0.0032 * t,  # metres per pipe of tightening
        "speed": 9.0 + 9.0 * t,
        "boost": 2.0 + 4.0 * t,
        "spacing": 22.0 - 8.0 * t,
    }


# one line per difficulty, index 0 = key "1" ... index 9 = key "0"
LEVEL_NAMES = (
    "very easy", "easy", "steady", "busy", "brisk",
    "tense", "hard", "very hard", "severe", "brutal",
)

LEVEL_BLURBS = (
    "huge gaps, slow pipes",
    "wide gaps, gentle pace",
    "roomy gaps, easy pace",
    "tighter, quicker pipes",
    "half-size gaps, brisk",
    "narrow now, no drifting",
    "small windows, fast",
    "thin slots at speed",
    "barely a gap, quicker",
    "tiny gaps, fastest",
)


_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def pad_right(text, width):
    return text + " " * max(0, width - len(_ANSI.sub("", text)))


def two_ends(left, right, width):
    gap = width - len(_ANSI.sub("", left)) - len(_ANSI.sub("", right))
    return left + " " * max(1, gap) + right


# ------------------------------------------------------------------ canvas ---

class Canvas:
    def __init__(self, width, height):
        self.width = width
        self.height = height
        self.cells = [[(" ", None) for _ in range(width)] for _ in range(height)]

    def put(self, x, y, char, colour):
        if 0 <= x < self.width and 0 <= y < self.height:
            self.cells[y][x] = (char, colour)

    def text(self, x, y, string, colour):
        for offset, char in enumerate(string):
            self.put(x + offset, y, char, colour)

    def panel(self, x, y, width, height):
        for row in range(y, y + height):
            for col in range(x, x + width):
                self.put(col, row, " ", None)

    def lines(self):
        out = []
        for row in self.cells:
            parts = []
            current = None
            for char, colour in row:
                if colour != current:
                    parts.append(RESET if colour is None else fg(colour))
                    current = colour
                parts.append(char)
            out.append("".join(parts) + RESET)
        return out


# ---------------------------------------------------------------- console ----

class Console:
    def __init__(self):
        self.saved = None
        if os.name == "nt":
            try:
                kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                out = kernel32.GetStdHandle(-11)
                mode = ctypes.c_uint32()
                if kernel32.GetConsoleMode(out, ctypes.byref(mode)):
                    kernel32.SetConsoleMode(out, mode.value | 0x0004)
                inp = kernel32.GetStdHandle(-10)
                in_mode = ctypes.c_uint32()
                if kernel32.GetConsoleMode(inp, ctypes.byref(in_mode)):
                    old = in_mode.value
                    kernel32.SetConsoleMode(inp, old & ~0x0006)
                    self.saved = (kernel32, inp, old)
            except Exception:
                self.saved = None
        sys.stdout.write("\x1b[?25l\x1b[2J\x1b[H")
        sys.stdout.flush()

    def close(self):
        sys.stdout.write(RESET + "\x1b[?25h\x1b[2J\x1b[H")
        sys.stdout.flush()
        if self.saved:
            kernel32, handle, mode = self.saved
            try:
                kernel32.SetConsoleMode(handle, mode)
            except Exception:
                pass
            self.saved = None


# ------------------------------------------------------------------- audio ---

class Beeper:
    # name: (start Hz, length ms, volume, end Hz)
    RECIPES = {
        "point": (1180, 70, 0.22, 1620),
        "hit": (300, 500, 0.3, 70),
        "start": (520, 140, 0.2, 900),
        "pick": (900, 60, 0.16, 1100),
    }

    def __init__(self, enabled=True):
        self.ws = None
        self.cache = {}
        self._keep = None
        if not enabled or os.name != "nt":
            return
        try:
            import winsound
            self.ws = winsound
        except Exception:
            self.ws = None

    @staticmethod
    def _wav(start, ms, volume=0.25, end=None, rate=22050):
        import io
        import struct
        import wave

        count = max(1, int(rate * ms / 1000))
        frames = bytearray()
        phase = 0.0
        for i in range(count):
            t = i / count
            freq = start if end is None else start + (end - start) * t
            phase += 2.0 * math.pi * freq / rate
            env = min(1.0, i / (0.005 * rate)) * min(1.0, (count - i) / (0.06 * rate))
            frames += struct.pack("<h", int(32767 * volume * env * math.sin(phase)))
        buf = io.BytesIO()
        with wave.open(buf, "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(rate)
            handle.writeframes(bytes(frames))
        return buf.getvalue()

    def note(self, name):
        recipe = self.RECIPES.get(name)
        if self.ws is None or recipe is None:
            return
        try:
            if name not in self.cache:
                self.cache[name] = self._wav(*recipe)
            data = self.cache[name]
            self._keep = data
            self.ws.PlaySound(
                data, self.ws.SND_MEMORY | self.ws.SND_ASYNC | self.ws.SND_NODEFAULT
            )
        except Exception:
            self.ws = None


# -------------------------------------------------------------------- game ---

class Pipe:
    __slots__ = ("x", "center", "half", "scored")

    def __init__(self, x, center, half):
        self.x = x
        self.center = center
        self.half = half
        self.scored = False


class Flappy:
    def __init__(self, kb, beeper, sim=False, fps=60, smooth=14.0, level=2):
        self.kb = kb
        self.beeper = beeper
        self.sim = sim
        self.fps = fps
        self.smooth = smooth
        self.level = max(0, min(9, level))
        self.best = self._load_best()
        self.prev_keys = set()
        self.key_state = {}
        self.key_hold = {}
        self.level_cooldown = 0.0
        self.quit = False
        self.time_limit = None
        self.pressure = 0.0
        self.reset()

    # -- state ---------------------------------------------------------------

    def reset(self):
        self.t = 0.0
        self.camera = 0.0
        self.y = 0.5
        self.pipes = []
        self.score = 0
        self.next_pipe = FIRST_PIPE
        self.state = "title"
        self.state_time = 0.0
        self.flash = 0.0

    @property
    def best_score(self):
        return self.best.get(self.level, 0)

    @property
    def level_line(self):
        """e.g. '4 · tighter, quicker pipes'"""
        return f"{level_label(self.level)} \u00b7 {LEVEL_BLURBS[self.level]}"

    def _load_best(self):
        try:
            with open(BEST_FILE, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            return {int(k): int(v) for k, v in data.items()}
        except (OSError, ValueError, TypeError):
            return {}

    def _save_best(self):
        try:
            with open(BEST_FILE, "w", encoding="utf-8") as handle:
                json.dump({str(k): v for k, v in self.best.items()}, handle)
        except OSError:
            pass

    @property
    def params(self):
        return level_params(self.level)

    @property
    def speed(self):
        p = self.params
        return p["speed"] + min(p["boost"], self.score * 0.3)

    @property
    def gap_half(self):
        p = self.params
        return max(p["gap_min"], p["gap"] - p["narrow"] * self.score)

    # -- input ---------------------------------------------------------------

    def read_inputs(self):
        if self.sim:
            return self.autopilot(), 0.0, set()
        pressure = max(self.kb.read(KEY_S), self.kb.read(KEY_D), self.kb.read(KEY_F))
        pressed = set()
        for code in NUMBER_KEYS + (SPACE,):
            value = self.kb.read(code)
            was = self.key_state.get(code, False)
            if was:
                self.key_hold[code] = self.key_hold.get(code, 0) + 1
                # a key left resting mid-travel must never stay latched, or it
                # would swallow every later press
                if code != SPACE and self.key_hold[code] > 120 and value < 0.75:
                    was = False
                    self.key_hold[code] = 0
            now = value > (KEY_RELEASE if was else KEY_PRESS)
            self.key_state[code] = now
            if not now:
                self.key_hold[code] = 0
            if now:
                pressed.add(code)
        return pressure, self.kb.read(KEY_ESC), pressed

    def autopilot(self):
        level = [
            p for p in self.pipes
            if p.x - self.camera > PLAYER_COL - PIPE_HALF_W - 3
        ]
        target = min(level, key=lambda p: p.x).center if level else 0.5
        return max(0.0, min(1.0, target))

    # -- difficulty ----------------------------------------------------------

    def set_level(self, index):
        index = max(0, min(9, index))
        if index == self.level or self.level_cooldown > 0.0:
            return
        self.level = index
        self.level_cooldown = LEVEL_COOLDOWN
        self.beeper.note("pick")
        # a live run keeps flying; the new difficulty shapes the pipes ahead
        self.next_pipe = max(self.next_pipe, self.camera + self.params["spacing"])

    # -- flow ----------------------------------------------------------------

    def _ready(self):
        self.score = 0
        self.camera = 0.0
        self.pipes = []
        self.next_pipe = FIRST_PIPE
        self.state = "ready"
        self.state_time = 0.0
        # start where the finger is; if nothing is held (say you just picked a
        # difficulty), hover in the middle instead of dropping onto the ground
        level = self.pressure if self.pressure > 0.15 else 0.5
        self.y = max(0.15, min(0.85, level))
        self.beeper.note("start")

    def update(self, dt, pressure, esc, pressed=()):
        self.pressure = pressure
        if esc > 0.6:
            self.quit = True

        pressed = set(pressed)
        fresh = pressed - self.prev_keys
        self.prev_keys = pressed
        for index, code in enumerate(NUMBER_KEYS):
            if code in fresh:
                self.set_level(index)
                if self.state == "dead":
                    # the score screen is a difficulty picker: any number flies it
                    self._ready()
        if SPACE in fresh:
            if self.state == "run":
                self.state = "paused"
                self.state_time = 0.0
            elif self.state == "paused":
                self.state = "run"
                self.state_time = 0.0

        self.t += dt
        self.state_time += dt
        self.flash = max(0.0, self.flash - dt * 3.0)
        self.level_cooldown = max(0.0, self.level_cooldown - dt)

        if self.state == "title":
            if pressure > 0.4:
                self._ready()
            return

        if self.state == "ready":
            if pressure > 0.15:
                target = max(0.1, min(0.95, pressure))
                self.y += (target - self.y) * min(1.0, dt * self.smooth)
            if self.state_time >= READY_TIME:
                self.state = "run"
                self.state_time = 0.0
            return

        if self.state == "paused":
            return

        if self.state == "dead":
            if pressure > 0.4 and self.state_time > 0.35:
                self._ready()
            return

        steps = max(1, int(dt / (1 / 120)) + 1)
        step = dt / steps
        for _ in range(steps):
            self._step(step, pressure)
            if self.state != "run":
                break

    def _spawn(self):
        while self.next_pipe < self.camera + FIELD_W + 6:
            half = self.gap_half
            low = half + 0.06
            high = 0.97 - half
            center = random.uniform(low, max(low, high))
            self.pipes.append(Pipe(self.next_pipe, center, half))
            self.next_pipe += self.params["spacing"]

    def _step(self, dt, pressure):
        if self.state != "run":
            return
        self.camera += self.speed * dt
        self._spawn()

        target = max(0.0, min(1.0, pressure))
        if target <= 0.15 and self.state_time < 1.6:
            # someone who just picked a difficulty gets a moment before gravity
            target = max(target, 0.4)
        self.y += (target - self.y) * min(1.0, dt * self.smooth)

        if self.y <= BIRD_R * 0.5:
            self._die()
            return

        px = PLAYER_COL
        for pipe in self.pipes:
            screen_x = pipe.x - self.camera
            if pipe.x < self.camera + px and not pipe.scored:
                pipe.scored = True
                self.score += 1
                self.flash = 0.6
                self.beeper.note("point")
            if abs(screen_x - px) <= PIPE_HALF_W + 0.4:
                if abs(self.y - pipe.center) > pipe.half - BIRD_R:
                    self._die()
                    return

        self.pipes = [p for p in self.pipes if p.x - self.camera > -8]

    def _die(self):
        self.state = "dead"
        self.state_time = 0.0
        self.flash = 1.0
        self.beeper.note("hit")
        if self.score > self.best.get(self.level, 0):
            self.best[self.level] = self.score
            self._save_best()

    # -- drawing -------------------------------------------------------------

    def _row(self, y):
        return int((1.0 - y) * (FIELD_H - 1))

    def draw(self):
        canvas = Canvas(FIELD_W, FIELD_H)

        for col in range(FIELD_W):
            canvas.put(col, GROUND_ROW, "\u2593", DIRT)

        for pipe in self.pipes:
            screen_x = int(round(pipe.x - self.camera))
            gap_top = self._row(pipe.center + pipe.half)
            gap_bottom = self._row(pipe.center - pipe.half)
            for col in range(screen_x - 2, screen_x + 2):
                for row in range(0, FIELD_H - 1):
                    if gap_top < row < gap_bottom:
                        continue
                    edge = row in (gap_top + 1, gap_bottom - 1) or col in (
                        screen_x - 2, screen_x + 1
                    )
                    canvas.put(col, row, "\u2588", PIPE_EDGE if edge else PIPE)

        if self.state != "title":  # the title panel covers the bird
            if self.state == "dead":
                bird = RED
            elif self.state == "paused":
                bird = mix(CYAN, GREY, 0.5)
            else:
                bird = mix(CYAN, WHITE, 0.45)
            canvas.put(PLAYER_COL, self._row(self.y), "\u25cf", bird)

        if self.state == "title":
            self._title_panel(canvas)
        elif self.state == "ready":
            self._overlay(canvas, [
                ("G E T   R E A D Y", CYAN),
                ("", None),
                ("press 1 - 0 for difficulty", GREY),
                ("", None),
                (self.level_line, level_colour(self.level)),
                ("", None),
                ("hold to fly", WHITE),
            ], scale_at=3)
        elif self.state == "paused":
            self._overlay(canvas, [
                ("P A U S E D", WHITE),
                ("", None),
                ("space to resume", GREY),
                ("", None),
                ("press 1 - 0 for difficulty", GREY),
                ("", None),
                (self.level_line, level_colour(self.level)),
                ("", None),
            ], scale_at=5)
        elif self.state == "dead":
            self._overlay(canvas, [
                ("G A M E   O V E R", RED),
                ("", None),
                (f"pipes {self.score}      best {self.best_score}", WHITE),
                ("", None),
                ("press 1 - 0 to fly that level", GREY),
                ("", None),
                (self.level_line, level_colour(self.level)),
                ("", None),
                ("or press S to fly again", GREY),
            ], scale_at=5)
        return canvas

    def _title_panel(self, canvas):
        lines = [
            ("F L A P P Y   W O O T", CYAN),
            ("", None),
            ("hold S (or D or F)", WHITE),
            ("to fly higher, ease off to sink", WHITE),
            ("", None),
            ("fly through the gaps", GOLD),
            ("touch anything = game over", GREY),
            ("", None),
            ("difficulty, press 1 - 0", GREY),
            ("", None),
            (self.level_line, level_colour(self.level)),
            ("", None),
            ("1 = easy        0 = brutal", GREY),
            ("", None),
            ("press S, D or F to start", WHITE),
        ]
        # the scale sits on the blank line under "difficulty"
        self._overlay(canvas, lines, scale_at=9)

    def _scale(self, canvas, row, left, width):
        """The 1-0 difficulty ladder, with the current level bracketed."""
        start = left + (width - 29) // 2
        for index in range(10):
            colour = level_colour(index)
            chosen = index == self.level
            canvas.put(start + index * 3, row, level_label(index),
                       colour if chosen else mix(colour, (60, 64, 78), 0.55))
            if chosen:
                canvas.put(start + index * 3 - 1, row, "[", colour)
                canvas.put(start + index * 3 + 1, row, "]", colour)

    def _overlay(self, canvas, lines, scale_at=None):
        width = max(max(len(text) for text, _ in lines), 31 if scale_at else 0) + 10
        height = len(lines) + 2
        left = (FIELD_W - width) // 2
        top = max(1, (FIELD_H - height) // 2)
        canvas.panel(left, top, width, height)
        for offset, (text, colour) in enumerate(lines):
            canvas.text(left + (width - len(text)) // 2, top + 1 + offset, text, colour)
        if scale_at is not None:
            self._scale(canvas, top + 1 + scale_at, left, width)

    def frame(self):
        canvas = self.draw()
        lines = [""]
        left_text = (
            f"{fg(GREY)}LEVEL{RESET} {fg(level_colour(self.level))}"
            f"{BOLD}{level_label(self.level)}{RESET}"
            f"    {fg(GREY)}PIPES{RESET} {BOLD}{fg(WHITE)}{self.score}{RESET}"
        )
        right_text = (
            f"{fg(GREY)}BEST{RESET} {fg(WHITE)}{self.best_score}{RESET}"
        )
        lines.append("  " + two_ends(left_text, right_text, FIELD_W))
        lines.append("  " + fg(RULE) + "\u2500" * FIELD_W + RESET)
        for line in canvas.lines():
            lines.append("  " + line)
        lines.append("")
        lines.append(
            f"  {fg(GREY)}hold to rise \u00b7 1-0 difficulty \u00b7 "
            f"space pause \u00b7 esc quits{RESET}"
        )
        while len(lines) < FRAME_LINES:
            lines.append("")
        return [pad_right(line, FIELD_W + 2) + "\x1b[K" for line in lines[:FRAME_LINES]]

    # -- keyboard lights -----------------------------------------------------

    def push_rgb(self):
        rgb = getattr(self.kb, "rgb", None) if self.kb is not None else None
        if not rgb or not rgb.enabled:
            return
        if self.state == "dead":
            base = (150, 12, 20)
        else:
            base = mix((120, 26, 150), (40, 210, 255), max(0.0, min(1.0, self.y)))
        if self.flash > 0.0:
            base = mix(base, (255, 255, 255), self.flash)
        pulse = 0.5 + 0.5 * math.sin(self.t * 2.0)
        ambient = tuple(min(90, int(c * (0.12 + 0.05 * pulse))) for c in base)

        keys = []
        number_row = rgb.home_row - 2
        if number_row >= 0:
            for index in range(10):
                colour = level_colour(index)
                if index == self.level:
                    keys.append((number_row, index + 1, colour))
                else:
                    keys.append((number_row, index + 1, tuple(int(c * 0.22) for c in colour)))

        row = rgb.home_row
        for column, colour in zip((1, 2, 3), ((70, 255, 190), (60, 220, 255), (140, 130, 255))):
            k = 0.28 + 0.72 * self.pressure
            keys.append((row, column, tuple(int(c * k) for c in colour)))
        rgb.paint(ambient, keys)

    # -- loop ----------------------------------------------------------------

    def run(self):
        clock = time.perf_counter()
        while not self.quit:
            started = time.perf_counter()
            dt = min(0.05, started - clock)
            clock = started
            pressure, esc, pressed = self.read_inputs()
            self.update(dt, pressure, esc, pressed)
            sys.stdout.write("\x1b[H" + "\n".join(self.frame()))
            sys.stdout.flush()
            self.push_rgb()
            if self.time_limit is not None and self.t >= self.time_limit:
                break
            spent = time.perf_counter() - started
            time.sleep(max(0.0, 1.0 / self.fps - spent))


def _install_close_guard(keyboard, console):
    """Restore the keyboard lights when the window is closed mid-game.

    Pressing esc runs the finally block, but clicking the window's X kills the
    process outright, which used to leave the board stuck on the last frame.
    """
    if os.name != "nt" or keyboard is None:
        return None

    def on_console_event(event):
        # only the "window is going away" events need us; Ctrl+C keeps its
        # normal behaviour and the finally block below still restores the lights
        if event not in (2, 5, 6):      # CTRL_CLOSE, CTRL_LOGOFF, CTRL_SHUTDOWN
            return 0
        try:
            keyboard.close()
        finally:
            console.close()
        return 0

    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handler = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint)(on_console_event)
        kernel32.SetConsoleCtrlHandler(handler, True)
        return handler  # keep the callback alive for the process lifetime
    except (OSError, ValueError):
        return None


def _wait_if_double_clicked():
    """Keep the window open when the exe was started from Explorer."""
    if not getattr(sys, "frozen", False):
        return
    try:
        input("\nPress Enter to close...")
    except (EOFError, KeyboardInterrupt):
        pass


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, OSError):
        pass

    parser = argparse.ArgumentParser(description="Woot Flappy - key depth is height")
    parser.add_argument("--sim", action="store_true", help="autopilot demo")
    parser.add_argument("--no-rgb", action="store_true", help="leave the lights alone")
    parser.add_argument("--mute", action="store_true")
    parser.add_argument("--fps", type=float, default=60.0)
    parser.add_argument(
        "--smooth", type=float, default=14.0,
        help="how quickly the bird follows your finger (higher = twitchier)",
    )
    parser.add_argument(
        "--level", type=int, default=3, choices=range(1, 11),
        help="1 = very easy ... 10 = key 0, brutal",
    )
    parser.add_argument("--seconds", type=float, default=None, help="quit after N seconds")
    args = parser.parse_args(argv)

    keyboard = None
    if not args.sim:
        try:
            keyboard = Keyboard(rgb=not args.no_rgb)
        except WootingError as exc:
            print("Could not open the Wooting SDK:")
            print("  " + str(exc).replace("\n", "\n  "))
            print("\nTry:  python flappy.py --sim   (demo without a keyboard)")
            _wait_if_double_clicked()
            return 2
        if keyboard.analog.device_count == 0:
            keyboard.close()
            print("The Analog SDK is installed but no analog keyboard answered.")
            print("Check the cable, open Wootility once, then try again.")
            _wait_if_double_clicked()
            return 2

    beeper = Beeper(enabled=not args.mute)
    console = Console()
    close_guard = _install_close_guard(keyboard, console)
    game = Flappy(
        keyboard, beeper, sim=args.sim, fps=args.fps,
        smooth=args.smooth, level=args.level - 1,
    )
    game.time_limit = args.seconds
    _ = close_guard  # the handler must outlive main's frame
    try:
        game.run()
    except KeyboardInterrupt:
        pass
    finally:
        if keyboard is not None:
            keyboard.close()
        console.close()
        if args.seconds is not None:
            print(
                f"[run finished] state={game.state} level={level_label(game.level)} "
                f"pipes={game.score} best={game.best_score}"
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
