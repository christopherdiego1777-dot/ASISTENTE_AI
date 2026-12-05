"""Frameless, transparent desktop HUD for ASISTENTE_AI.

The overlay draws only a living orb, the status caption, a transient answer and
the writing line.  Everything else is keyed out so Windows renders it fully
transparent.  tkinter is imported lazily so the CLI and the web API never need a
display.
"""

from __future__ import annotations

import logging
import os
import queue
import threading
import time
from pathlib import Path
from typing import Any

from .input_buffer import TextBuffer
from .orb import FRAME_COUNT, OrbState, color_for, frame_rate, pulse_for, spin_for

logger = logging.getLogger(__name__)

try:  # Pillow renders a smooth, anti-aliased orb. Fallback: flat canvas ovals.
    from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageTk

    _HAS_PIL = True
    _RESAMPLE = getattr(Image, "Resampling", Image).LANCZOS
except Exception:  # pragma: no cover - Pillow is an optional enhancement
    _HAS_PIL = False
    _RESAMPLE = None

# Windows renders every pixel of this exact colour fully transparent.
KEY_COLOR = "#010203"
WINDOW_WIDTH = 640
WINDOW_HEIGHT = 480

ORB_CENTER_X = WINDOW_WIDTH / 2
ORB_CENTER_Y = 112.0
ORB_IMAGE_SIZE = 220

STATUS_Y = 214
RESPONSE_CENTER_Y = 286
RESPONSE_MAX_WIDTH = 480

INPUT_LEFT = 96
INPUT_RIGHT = WINDOW_WIDTH - 96
INPUT_Y = 410
INPUT_LINE_Y = 432

TICK_MS = 33
REVEAL_CPS = 60.0
HOLD_SECONDS = 9.0
FADE_SECONDS = 0.9
MAX_INPUT_CHARS = 300

COLOR_TEXT = "#EAF2FF"
COLOR_PLACEHOLDER = "#4E5E78"
COLOR_ACCENT = "#5BB8FF"
COLOR_LINE = "#28425E"
COLOR_CLOSE = "#3A4862"
COLOR_SHADOW = "#000000"

PLACEHOLDER = "Escribe un mensaje"


class AssistantWindow:
    """Transparent HUD that delegates every request to an Assistant instance."""

    def __init__(
        self,
        assistant: Any,
        settings: Any,
        voice: Any,
        stop_event: threading.Event,
    ) -> None:
        self._assistant = assistant
        self._settings = settings
        self._voice = voice
        self._stop_event = stop_event

        self._results: queue.Queue[str] = queue.Queue()
        self._root: Any = None
        self._canvas: Any = None
        self._buffer = TextBuffer()

        self._orb_state = OrbState.IDLE
        self._orb_phase = 0.0
        self._last_tick = 0.0
        self._orb_cache: dict[tuple[OrbState, int], Any] = {}
        self._orb_item: Any = None
        self._fallback_items: list[Any] = []

        self._status_item: Any = None
        self._status_shadow_item: Any = None

        self._input_item: Any = None
        self._input_shadow_item: Any = None
        self._caret_item: Any = None
        self._caret_x = float(INPUT_LEFT)
        self._caret_visible = True
        self._last_blink = 0.0

        self._close_item: Any = None

        self._response_item: Any = None
        self._response_photo: Any = None
        self._response_text = ""
        self._reveal_index = 0
        self._reveal_start = 0.0
        self._hold_until = 0.0
        self._fade_start = 0.0

        self._busy = False
        self._warmed = False
        self._drag: tuple[int, int, int, int] | None = None
        self._speak = bool(getattr(settings, "voice_enabled", False)) and bool(
            getattr(voice, "can_speak", False)
        )

        self._input_font: Any = None
        self._status_font: Any = None
        self._response_font: Any = None
        self._pil_font: Any = None

    # ------------------------------------------------------------------ setup
    def run(self) -> None:
        """Create the overlay and block until the session ends."""
        import tkinter as tk
        from tkinter import font as tkfont

        root = tk.Tk()
        root.overrideredirect(True)
        root.configure(bg=KEY_COLOR)
        root.attributes("-topmost", True)
        try:
            root.attributes("-transparentcolor", KEY_COLOR)
        except Exception:  # pragma: no cover - non-Windows fallback
            root.attributes("-alpha", 0.94)

        screen_w = root.winfo_screenwidth()
        screen_h = root.winfo_screenheight()
        pos_x = max(0, (screen_w - WINDOW_WIDTH) // 2)
        pos_y = max(0, int(screen_h * 0.52))
        root.geometry(f"{WINDOW_WIDTH}x{WINDOW_HEIGHT}+{pos_x}+{pos_y}")

        canvas = tk.Canvas(
            root,
            width=WINDOW_WIDTH,
            height=WINDOW_HEIGHT,
            bg=KEY_COLOR,
            highlightthickness=0,
            bd=0,
        )
        canvas.pack(fill="both", expand=True)

        self._root = root
        self._canvas = canvas
        self._input_font = tkfont.Font(family="Segoe UI", size=16)
        self._status_font = tkfont.Font(family="Segoe UI Semibold", size=9)
        self._response_font = tkfont.Font(family="Segoe UI", size=14)
        self._load_pil_font()

        self._build_static_items()
        self._refresh_input()
        self._set_state(OrbState.IDLE)

        root.bind("<Key>", self._on_key)
        root.bind("<ButtonPress-1>", self._on_press)
        root.bind("<B1-Motion>", self._on_drag)
        root.bind("<ButtonRelease-1>", self._on_release)
        root.protocol("WM_DELETE_WINDOW", self._close)
        root.after(120, root.focus_force)
        root.after(160, self._tick)
        root.after(350, self._greet)
        root.mainloop()

    def _greet(self) -> None:
        """Ask the assistant for the startup briefing without blocking the UI."""
        if self._busy:
            return
        self._busy = True
        self._set_state(OrbState.THINKING, "ANALIZANDO TU PC" if not self._warmed else "SALUDANDO")
        threading.Thread(target=self._greet_worker, daemon=True).start()

    def _greet_worker(self) -> None:
        warm_up = getattr(self._assistant, "warm_up", None)
        try:
            text = warm_up() if callable(warm_up) else ""
        except Exception:
            logger.exception("The startup briefing failed")
            text = ""
        if text:
            self._results.put(text)
        self._warmed = True

    def _load_pil_font(self) -> None:
        if not _HAS_PIL:
            return
        fonts_dir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        candidates = [
            fonts_dir / "segoeui.ttf",
            "segoeui.ttf",
            fonts_dir / "arial.ttf",
            "arial.ttf",
        ]
        for candidate in candidates:
            try:
                self._pil_font = ImageFont.truetype(str(candidate), 19)
                return
            except Exception:
                continue
        self._pil_font = ImageFont.load_default()

    def _build_static_items(self) -> None:
        canvas = self._canvas

        canvas.create_line(
            INPUT_LEFT,
            INPUT_LINE_Y,
            INPUT_RIGHT,
            INPUT_LINE_Y,
            fill=COLOR_LINE,
            width=1,
        )

        self._input_shadow_item = canvas.create_text(
            INPUT_LEFT + 1,
            INPUT_Y + 1,
            anchor="w",
            text="",
            font=self._input_font,
            fill=COLOR_SHADOW,
        )
        self._input_item = canvas.create_text(
            INPUT_LEFT,
            INPUT_Y,
            anchor="w",
            text="",
            font=self._input_font,
            fill=COLOR_TEXT,
        )
        self._caret_item = canvas.create_line(
            INPUT_LEFT, INPUT_Y - 14, INPUT_LEFT, INPUT_Y + 14, fill=COLOR_ACCENT, width=2
        )

        self._close_item = canvas.create_text(
            WINDOW_WIDTH - 26,
            28,
            text="\u00d7",
            font=("Segoe UI", 14),
            fill=COLOR_CLOSE,
            tags=("close",),
        )
        canvas.tag_bind("close", "<Button-1>", lambda _event: self._close())
        canvas.tag_bind(
            "close",
            "<Enter>",
            lambda _event: canvas.itemconfigure(self._close_item, fill=COLOR_TEXT),
        )
        canvas.tag_bind(
            "close",
            "<Leave>",
            lambda _event: canvas.itemconfigure(self._close_item, fill=COLOR_CLOSE),
        )

    # -------------------------------------------------------------- animation
    def _tick(self) -> None:
        if self._root is None:
            return
        now = time.perf_counter()
        dt = 0.0 if not self._last_tick else max(0.0, now - self._last_tick)
        self._last_tick = now
        self._advance_orb(dt)
        self._drain_results()
        self._update_reveal(now)
        self._blink_caret(now)
        if self._stop_event.is_set():
            self._close()
            return
        self._root.after(TICK_MS, self._tick)

    def _advance_orb(self, dt: float) -> None:
        state = self._orb_state
        # frame_rate() is frames per second; FRAME_COUNT frames make one cycle.
        self._orb_phase = (self._orb_phase + dt * frame_rate(state) / FRAME_COUNT) % 1.0
        index = int(self._orb_phase * FRAME_COUNT) % FRAME_COUNT
        if _HAS_PIL:
            photo = self._render_orb(state, index)
            if self._orb_item is None:
                self._orb_item = self._canvas.create_image(
                    ORB_CENTER_X, ORB_CENTER_Y, image=photo, anchor="center"
                )
            else:
                self._canvas.itemconfigure(self._orb_item, image=photo)
        else:
            self._draw_orb_fallback(state, index / FRAME_COUNT)

    def _render_orb(self, state: OrbState, index: int) -> Any:
        key = (state, index)
        cached = self._orb_cache.get(key)
        if cached is not None:
            return cached
        image = self._paint_orb(state, index / FRAME_COUNT)
        photo = ImageTk.PhotoImage(image)
        self._orb_cache[key] = photo
        return photo

    def _paint_orb(self, state: OrbState, phase: float) -> Any:
        size = ORB_IMAGE_SIZE
        scale = 2
        canvas_size = size * scale
        image = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        center = canvas_size / 2.0
        red, green, blue = color_for(state, phase)
        pulse = pulse_for(state, phase)

        # Soft outer glow.
        glow = (48 + 9 * pulse) * scale
        for step in range(22, 0, -1):
            radius = glow * (step / 22.0)
            alpha = int(3 + 12 * (1.0 - step / 22.0) ** 2)
            draw.ellipse(
                (center - radius, center - radius, center + radius, center + radius),
                fill=(red, green, blue, alpha),
            )

        # Ripples make "thinking" read as active and alive.
        if state is OrbState.THINKING:
            for index in range(3):
                progress = (phase * 3.0 + index / 3.0) % 1.0
                ripple = (30 + 58 * progress) * scale
                alpha = int(110 * (1.0 - progress))
                draw.ellipse(
                    (center - ripple, center - ripple, center + ripple, center + ripple),
                    outline=(red, green, blue, alpha),
                    width=int(1.8 * scale),
                )

        # Rotating arcs for thinking / responding.
        if state in (OrbState.THINKING, OrbState.RESPONDING):
            ring = (34 + 2.5 * pulse) * scale
            start = spin_for(state, phase) * 360.0
            span = 92.0 if state is OrbState.THINKING else 64.0
            for offset in (0.0, 120.0, 240.0):
                begin = start + offset
                draw.arc(
                    (center - ring, center - ring, center + ring, center + ring),
                    begin,
                    begin + span,
                    fill=(red, green, blue, 210),
                    width=int(2.3 * scale),
                )

        # Solid luminous core.
        core = (22 + 2.4 * pulse) * scale
        for step in range(18, 0, -1):
            radius = core * (step / 18.0)
            alpha = int(255 * (1.0 - 0.55 * step / 18.0))
            lift = int(48 * (1.0 - step / 18.0))
            draw.ellipse(
                (center - radius, center - radius, center + radius, center + radius),
                fill=(
                    min(255, red + lift),
                    min(255, green + lift),
                    min(255, blue + lift),
                    alpha,
                ),
            )

        image = image.filter(ImageFilter.GaussianBlur(0.8 * scale))
        return image.resize((size, size), _RESAMPLE)

    def _draw_orb_fallback(self, state: OrbState, phase: float) -> None:
        for item in self._fallback_items:
            self._canvas.delete(item)
        self._fallback_items.clear()
        red, green, blue = color_for(state, phase)
        pulse = pulse_for(state, phase)
        for step, factor in ((3, 1.55), (2, 1.25), (1, 0.95)):
            radius = (18 + 3 * pulse) * factor
            shade = 1.0 - 0.28 * step
            self._fallback_items.append(
                self._canvas.create_oval(
                    ORB_CENTER_X - radius,
                    ORB_CENTER_Y - radius,
                    ORB_CENTER_X + radius,
                    ORB_CENTER_Y + radius,
                    outline="",
                    fill=(
                        f"#{int(red * shade):02x}"
                        f"{int(green * shade):02x}"
                        f"{int(blue * shade):02x}"
                    ),
                )
            )

    # ------------------------------------------------------------------ state
    def _set_state(self, state: OrbState, label: str = "") -> None:
        self._orb_state = state
        if label:
            self._draw_status(label)
        else:
            self._clear_status()

    def _draw_status(self, label: str) -> None:
        text = " ".join(label.upper())
        if self._status_item is None:
            self._status_shadow_item = self._canvas.create_text(
                ORB_CENTER_X + 1,
                STATUS_Y + 1,
                text=text,
                font=self._status_font,
                fill=COLOR_SHADOW,
            )
            self._status_item = self._canvas.create_text(
                ORB_CENTER_X,
                STATUS_Y,
                text=text,
                font=self._status_font,
                fill=COLOR_ACCENT,
            )
        else:
            self._canvas.itemconfigure(self._status_item, text=text)
            self._canvas.itemconfigure(self._status_shadow_item, text=text)

    def _clear_status(self) -> None:
        for attr in ("_status_item", "_status_shadow_item"):
            item = getattr(self, attr)
            if item is not None:
                self._canvas.delete(item)
                setattr(self, attr, None)

    # ------------------------------------------------------------------ input
    def _on_key(self, event: Any) -> str:
        keysym = event.keysym
        control = bool(event.state & 0x0004)
        if keysym == "Return":
            return self._submit()
        if keysym == "Escape":
            self._close()
            return "break"
        if control and keysym.lower() == "v":
            self._paste()
        elif keysym == "BackSpace":
            self._buffer.backspace()
        elif keysym == "Delete":
            self._buffer.delete()
        elif keysym == "Left":
            self._buffer.move_left()
        elif keysym == "Right":
            self._buffer.move_right()
        elif keysym == "Home":
            self._buffer.home()
        elif keysym == "End":
            self._buffer.end()
        elif event.char and event.char.isprintable() and len(self._buffer) < MAX_INPUT_CHARS:
            self._buffer.insert(event.char)
            if self._response_text and not self._busy:
                self._hide_response()
                self._set_state(OrbState.IDLE)
        else:
            return "break"
        self._refresh_input()
        return "break"

    def _paste(self) -> None:
        try:
            clip = self._root.clipboard_get()
        except Exception:
            return
        clean = " ".join(str(clip).split())
        if clean:
            room = MAX_INPUT_CHARS - len(self._buffer)
            self._buffer.insert(clean[:room])

    def _refresh_input(self) -> None:
        if self._canvas is None:
            return
        text = self._buffer.text
        caret = self._buffer.caret
        max_width = INPUT_RIGHT - INPUT_LEFT - 6

        if text:
            start = 0
            while start < caret and self._measure_input(text[start:caret]) > max_width:
                start += 1
            visible = text[start:]
            color = COLOR_TEXT
        else:
            start = 0
            visible = PLACEHOLDER
            color = COLOR_PLACEHOLDER

        self._canvas.itemconfigure(self._input_shadow_item, text=visible, fill=COLOR_SHADOW)
        self._canvas.itemconfigure(self._input_item, text=visible, fill=color)
        prefix = text[start:caret] if text else ""
        self._caret_x = INPUT_LEFT + self._measure_input(prefix)
        self._caret_visible = True
        self._last_blink = time.perf_counter()
        self._update_caret()

    def _measure_input(self, text: str) -> int:
        if not text:
            return 0
        return self._input_font.measure(text)

    def _update_caret(self) -> None:
        if self._caret_item is None:
            return
        if self._caret_visible:
            self._canvas.itemconfigure(self._caret_item, state="normal")
            self._canvas.coords(
                self._caret_item, self._caret_x, INPUT_Y - 14, self._caret_x, INPUT_Y + 14
            )
        else:
            self._canvas.itemconfigure(self._caret_item, state="hidden")

    def _blink_caret(self, now: float) -> None:
        if now - self._last_blink < 0.55:
            return
        self._last_blink = now
        self._caret_visible = not self._caret_visible
        self._update_caret()

    # ----------------------------------------------------------------- submit
    def _submit(self) -> str:
        if self._root is None or self._busy:
            return "break"
        query = self._buffer.text.strip()
        if not query:
            return "break"
        self._buffer.clear()
        self._refresh_input()
        self._hide_response()
        self._busy = True
        self._set_state(OrbState.THINKING, "PENSANDO")
        threading.Thread(target=self._worker, args=(query,), daemon=True).start()
        return "break"

    def _worker(self, query: str) -> None:
        try:
            response = self._assistant.respond(query)
        except Exception:
            logger.exception("The HUD request failed unexpectedly")
            response = "No se pudo completar la solicitud. Revisa los registros."
        self._results.put(response)

    def _drain_results(self) -> None:
        while True:
            try:
                payload = self._results.get_nowait()
            except queue.Empty:
                return
            self._busy = False
            self._set_response(payload)
            if self._speak and payload:
                threading.Thread(
                    target=self._voice.speak, args=(payload,), daemon=True
                ).start()

    # --------------------------------------------------------------- response
    def _set_response(self, text: str) -> None:
        self._response_text = (text or "").strip()
        if not self._response_text:
            self._set_state(OrbState.IDLE)
            return
        self._reveal_index = 0
        self._reveal_start = time.perf_counter()
        self._hold_until = 0.0
        self._fade_start = 0.0
        self._set_state(OrbState.RESPONDING, "RESPONDIENDO")
        self._render_response(1.0, 1)

    def _update_reveal(self, now: float) -> None:
        if not self._response_text:
            return
        if self._reveal_index < len(self._response_text):
            target = int((now - self._reveal_start) * REVEAL_CPS)
            if target > self._reveal_index:
                self._reveal_index = min(target, len(self._response_text))
                self._render_response(1.0, self._reveal_index)
                if self._reveal_index >= len(self._response_text):
                    # Longer answers stay a little longer so they can be read.
                    self._hold_until = now + max(
                        HOLD_SECONDS, min(20.0, len(self._response_text) * 0.06)
                    )
            return
        if self._hold_until and now >= self._hold_until:
            if not self._fade_start:
                self._fade_start = now
            alpha = 1.0 - (now - self._fade_start) / FADE_SECONDS
            if alpha <= 0.02:
                self._hide_response()
                self._set_state(OrbState.IDLE)
            else:
                self._render_response(alpha, len(self._response_text))

    def _render_response(self, alpha: float, count: int) -> None:
        if self._canvas is None:
            return
        visible = self._response_text[:count]
        if not visible or alpha <= 0.02:
            return
        lines = self._wrap(visible, RESPONSE_MAX_WIDTH)
        if not lines:
            return
        if _HAS_PIL:
            photo = self._response_image(lines, alpha)
            self._response_photo = photo
            if self._response_item is None:
                self._response_item = self._canvas.create_image(
                    WINDOW_WIDTH / 2,
                    RESPONSE_CENTER_Y,
                    image=photo,
                    anchor="center",
                    tags=("response",),
                )
            else:
                self._canvas.itemconfigure(self._response_item, image=photo)
        else:
            text = "\n".join(lines)
            if self._response_item is None:
                self._response_item = self._canvas.create_text(
                    WINDOW_WIDTH / 2,
                    RESPONSE_CENTER_Y,
                    text=text,
                    fill=COLOR_TEXT,
                    font=self._response_font,
                    justify="center",
                    tags=("response",),
                )
            else:
                self._canvas.itemconfigure(self._response_item, text=text)

    def _response_image(self, lines: list[str], alpha: float) -> Any:
        line_height = 27
        pad = 12
        width = RESPONSE_MAX_WIDTH + 40
        height = line_height * len(lines) + pad * 2
        image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        strength = int(255 * max(0.0, min(1.0, alpha)))
        for index, line in enumerate(lines):
            box = draw.textbbox((0, 0), line, font=self._pil_font)
            text_width = box[2] - box[0]
            pos_x = (width - text_width) / 2 - box[0]
            pos_y = pad + index * line_height - box[1]
            draw.text(
                (pos_x + 1, pos_y + 2),
                line,
                font=self._pil_font,
                fill=(0, 0, 0, int(strength * 0.78)),
            )
            draw.text(
                (pos_x, pos_y),
                line,
                font=self._pil_font,
                fill=(234, 242, 255, strength),
            )
        return ImageTk.PhotoImage(image)

    def _wrap(self, text: str, max_width: float, max_lines: int = 4) -> list[str]:
        words = text.split()
        if not words:
            return []
        lines: list[str] = []
        current = ""
        for word in words:
            trial = word if not current else f"{current} {word}"
            if not current or self._measure(trial) <= max_width:
                current = trial
            else:
                lines.append(current)
                current = word
        if current:
            lines.append(current)
        if len(lines) > max_lines:
            lines = lines[:max_lines]
            lines[-1] = lines[-1].rstrip() + "\u2026"
        return lines

    def _measure(self, text: str) -> float:
        if _HAS_PIL and self._pil_font is not None:
            return self._pil_font.getlength(text)
        return self._response_font.measure(text)

    def _hide_response(self) -> None:
        self._response_text = ""
        self._response_photo = None
        self._reveal_index = 0
        self._hold_until = 0.0
        self._fade_start = 0.0
        if self._response_item is not None and self._canvas is not None:
            self._canvas.delete(self._response_item)
            self._response_item = None

    # --------------------------------------------------------------- dragging
    def _on_press(self, event: Any) -> None:
        if self._root is not None:
            self._root.focus_force()
        self._drag = (
            event.x_root,
            event.y_root,
            self._root.winfo_x(),
            self._root.winfo_y(),
        )

    def _on_drag(self, event: Any) -> None:
        if self._drag is None or self._root is None:
            return
        start_x, start_y, win_x, win_y = self._drag
        self._root.geometry(
            f"+{win_x + event.x_root - start_x}+{win_y + event.y_root - start_y}"
        )

    def _on_release(self, _event: Any) -> None:
        self._drag = None

    # ------------------------------------------------------------------ close
    def _close(self) -> None:
        if self._root is None:
            return
        self._stop_event.set()
        root = self._root
        self._root = None
        logger.info("Closing the graphical interface")
        root.destroy()
