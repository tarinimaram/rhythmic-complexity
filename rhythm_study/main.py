"""
Expected folder structure (see also docs/ARCHITECTURE.md):

rhythm_study/
    main.py                 ← run this (study app)
    audio/                  ← trial stimuli
        rhythm_alone/       ← Phase 2 record step / Phase 1 rhythm-alone block
        beat_alone/         ← Phase 3 record step
        twelve_eight/       ← listen (12/8) for Phases 1–3
        three_four/         ← listen (3/4) for Phases 1–3
    beat_example/ / rhythm_example/ / beat_rhythm_example/  ← optional instruction clips
    data/                   ← LIVE session output only
        phase_2_recordings/
        phase_3_recordings/
        responses_demo.csv / responses_demo_table.html
    tools/                  ← offline scripts (DB / demo tables) — not needed to run the study
    demos/                  ← fake demo UI + spreadsheet tables — deletable later
    docs/ARCHITECTURE.md
"""

import tkinter as tk
from tkinter import ttk, messagebox
from pathlib import Path
import csv
import html
import re
import threading
import time
import wave
from datetime import datetime
from typing import Callable, Optional

# Used for compressed audio when we skip pygame.mixer.Sound on the GUI thread (see get_audio_duration_seconds).
_DEFAULT_COMPRESS_DURATION_SEC = 30.0

# Progress bar refresh: ~20 updates/sec is smooth enough and reduces main-thread work vs ~30/sec.
_TIMELINE_TICK_MS = 50

# Visual test: extra left inset for Phase 2/3 audio example rows only (not the section label).
# Set to 0 to revert to the previous left-indented rows.
_AUDIO_EXAMPLE_ROWS_EXTRA_INDENT = 40

# Phase 2/3 instruction-page audio examples only (not trial playback).
_INSTRUCTION_EXAMPLE_PREVIEW_SEC = 4.0

# ---------------------------------------------------------------------------
# Flat study UI (set False to revert toward default ttk / system progress bar)
# ---------------------------------------------------------------------------
USE_FLAT_STUDY_UI = True


def extract_rhythm_id(path: Path) -> str | None:
    """Pull R1, R12, etc. from a filename like '... R3).mp3'."""
    match = re.search(r"R(\d+)", path.stem, re.IGNORECASE)
    if not match:
        return None
    return f"R{match.group(1)}"


def meter_folder_label(block_key: str) -> str:
    """Display label for meter (shown in UI)."""
    return {"twelve_eight": "12/8", "three_four": "3/4"}.get(block_key, block_key)


def meter_storage_folder(block_key: str) -> str:
    """Folder name on disk (no slashes)."""
    return {"twelve_eight": "12-8", "three_four": "3-4"}.get(block_key, block_key)


def sanitize_session_label(raw: str) -> str:
    """Make a filesystem-safe session label from user input."""
    s = raw.strip()
    if not s:
        return ""
    s = re.sub(r"[^\w\-]+", "_", s, flags=re.UNICODE)
    s = re.sub(r"_+", "_", s).strip("_")
    return s[:80]


# Phase 1 beat-context blocks (12/8 and 3/4) only use this subset.
# Rhythm-alone trials include every file in audio/rhythm_alone/.
# Phase 2/3 still use R1–R12.
PHASE1_INCLUDED_RHYTHMS = frozenset({"R1", "R3", "R5", "R6", "R8", "R10", "R12"})


class TimelineProgressBar:
    """
    Simple flat progress bar (canvas) — same configure(value=, maximum=) API as ttk.Progressbar.
    Used on trial pages when USE_FLAT_STUDY_UI is True.
    """

    def __init__(self, parent: ttk.Frame, controller: "App") -> None:
        self._controller = controller
        self._maximum = 1.0
        self._value = 0.0
        self._frame = tk.Frame(parent, bg=controller.COLORS["bg"])
        self._canvas = tk.Canvas(
            self._frame,
            height=self._bar_height(),
            highlightthickness=1,
            highlightbackground=controller.COLORS["progress_border"],
            highlightcolor=controller.COLORS["progress_border"],
            bg=controller.COLORS["progress_trough"],
            bd=0,
        )
        self._canvas.pack(fill="x")
        self._canvas.bind("<Configure>", lambda _e: self._paint())

    def _bar_height(self) -> int:
        return max(18, int(round(22 * self._controller._ui_scale)))

    def pack(self, **kwargs) -> None:
        self._frame.pack(**kwargs)

    def configure(self, cnf: dict | None = None, **kwargs) -> None:
        if cnf:
            kwargs.update(cnf)
        if "maximum" in kwargs:
            self._maximum = max(1.0, float(kwargs["maximum"]))
        if "value" in kwargs:
            self._value = max(0.0, float(kwargs["value"]))
        self._paint()

    config = configure

    def refresh_scale(self) -> None:
        self._canvas.configure(height=self._bar_height())
        self._paint()

    def _paint(self) -> None:
        self._canvas.delete("all")
        w = self._canvas.winfo_width()
        h = self._canvas.winfo_height()
        if w < 4 or h < 4:
            return
        frac = 0.0 if self._maximum <= 0 else min(1.0, self._value / self._maximum)
        fill_w = int((w - 2) * frac)
        if fill_w > 0:
            self._canvas.create_rectangle(
                1,
                1,
                1 + fill_w,
                h - 1,
                fill=self._controller.COLORS["button"],
                outline="",
            )


def setup_playback_timeline(
    parent: ttk.Frame,
    controller: "App",
) -> tuple[ttk.Frame, tk.Canvas, TimelineProgressBar | ttk.Progressbar]:
    """Shared Playback Timeline: title, marker band, and progress bar."""
    s = controller._ui_scale
    if USE_FLAT_STUDY_UI:
        gap_below_title = max(4, int(round(6 * s)))
        marker_pad = (max(1, int(round(2 * s))), max(3, int(round(5 * s))))
        gap_above_bar = max(3, int(round(4 * s)))
    else:
        gap_below_title = max(10, int(round(14 * s)))
        marker_pad = (max(2, int(round(4 * s))), max(6, int(round(10 * s))))
        gap_above_bar = max(6, int(round(8 * s)))
    footer_pady = max(18, int(round(22 * s)))

    ttk.Label(parent, text="Audio Timeline", style="Timeline.TLabel").pack(
        pady=(0, gap_below_title)
    )
    timeline = ttk.Frame(parent)
    timeline.pack(fill="x", pady=(0, footer_pady))

    marker_canvas = tk.Canvas(
        timeline,
        height=controller.timeline_marker_canvas_height(),
        bg=controller.COLORS["bg"],
        highlightthickness=0,
        bd=0,
    )
    marker_canvas.pack(fill="x", pady=marker_pad)

    if USE_FLAT_STUDY_UI:
        progress_bar: TimelineProgressBar | ttk.Progressbar = TimelineProgressBar(
            timeline, controller
        )
    else:
        progress_bar = ttk.Progressbar(
            timeline,
            mode="determinate",
            maximum=1,
            value=0,
            style="Timeline.Horizontal.TProgressbar",
        )
    progress_bar.pack(fill="x", pady=(gap_above_bar, 0))
    return timeline, marker_canvas, progress_bar


def add_instruction_audio_examples(
    parent: ttk.Frame,
    controller: "App",
    wrap_labels: list,
    example_icon_labels: list[tk.Label],
    example_text_labels: list[tk.Label],
    *,
    section_label: str,
    rows: list[tuple[Path | None, str]],
) -> None:
    """Audio example block under instruction #2 (Phase 2/3 instruction pages)."""
    s = controller._ui_scale
    sub_indent = max(14, int(round(20 * s)))
    row_gap = max(4, int(round(5 * s)))
    gap_before_step3 = max(8, int(round(10 * s)))
    icon_pad_y = max(4, int(round(5 * s)))
    icon_pad_x = max(2, int(round(4 * s)))
    icon_text_gap = max(2, int(round(4 * s)))

    text_font = controller.FONTS["instruction_example"]
    icon_font = controller.FONTS["instruction_example_icon"]
    bg = controller.COLORS["bg"]

    quick = ttk.Label(parent, text=section_label, style="Muted.TLabel", justify="left")
    quick.pack(anchor="w", pady=(0, max(3, int(round(4 * s)))))
    wrap_labels.append(quick)

    rows_indent = sub_indent + max(0, int(round(_AUDIO_EXAMPLE_ROWS_EXTRA_INDENT * s)))
    examples_block = ttk.Frame(parent)
    examples_block.pack(anchor="w", padx=(rows_indent, 0), pady=(0, gap_before_step3))

    def play_example(p: Path | None) -> None:
        if p is None or not p.exists():
            messagebox.showinfo("Example", "Example audio file not found.")
            return
        controller.play_instruction_audio_example(p)

    for i, (path, description) in enumerate(rows):
        enabled = path is not None and path.exists()
        fg = controller.COLORS["text"] if enabled else controller.COLORS["muted_text"]
        cursor = "hand2" if enabled else ""
        is_last = i == len(rows) - 1

        row = tk.Frame(examples_block, bg=bg, cursor=cursor)
        row.pack(anchor="w", pady=(0, 0 if is_last else row_gap))

        spk = tk.Label(
            row,
            text="🔊",
            bg=bg,
            fg=fg,
            font=icon_font,
            bd=0,
            padx=icon_pad_x,
            pady=icon_pad_y,
            cursor=cursor,
        )
        spk.pack(side=tk.LEFT)

        caption_text = (
            description if enabled else description + "  (Example audio file not found.)"
        )
        cap = tk.Label(
            row,
            text=caption_text,
            bg=bg,
            fg=fg,
            font=text_font,
            bd=0,
            justify="left",
            anchor="w",
            cursor=cursor,
        )
        cap.pack(side=tk.LEFT, padx=(icon_text_gap, 0))

        example_icon_labels.append(spk)
        example_text_labels.append(cap)

        if enabled:

            def _on_click(_event: tk.Event | None = None, p: Path | None = path) -> None:
                play_example(p)

            for widget in (row, spk, cap):
                widget.bind("<Button-1>", _on_click)


class App(tk.Tk):
    def _fonts_for_scale(self, scale: float) -> dict:
        """
        Build font tuples scaled by window size (beginner-friendly).

        When the window gets wider (including fullscreen), we bump *scale* slightly
        so text and controls stay large and readable instead of staying tiny in the middle.
        """

        def sz(points: int) -> int:
            return max(10, int(round(points * scale)))

        return {
            "base": ("TkDefaultFont", sz(18)),
            "small": ("TkDefaultFont", sz(15)),
            "title": ("TkDefaultFont", sz(28), "bold"),
            "subtitle": ("TkDefaultFont", sz(21), "bold"),
            # Instructions: title even larger than other pages for scanning in a lab.
            "instructions_title": ("TkDefaultFont", sz(36), "bold"),
            "instructions_body": ("TkDefaultFont", sz(22)),
            "instructions_muted": ("TkDefaultFont", sz(18)),
            # Phase 2/3 audio example rows (larger than small, smaller than body).
            "instruction_example": ("TkDefaultFont", sz(17)),
            "instruction_example_icon": ("TkDefaultFont", sz(22)),
            # Title / intro screen (study name).
            "hero": ("TkDefaultFont", sz(38), "bold"),
            # Rating numbers: large and bold for easy clicking / reading.
            "rating_num": ("TkDefaultFont", sz(28), "bold"),
        }

    def _apply_ttk_styles(self) -> None:
        """Re-apply ttk styles after font scale changes (window resize / fullscreen)."""
        style = self._ttk_style
        pt = lambda n: max(8, int(round(n * self._ui_scale)))
        btn_pad_x = pt(22)
        btn_pad_y = pt(10)
        sec_pad_x = pt(20)
        sec_pad_y = pt(9)
        begin_pad_x = pt(28)
        begin_pad_y = pt(13)
        rating_pad_x = pt(22)
        rating_pad_y = pt(16)
        bar_thickness = max(22, int(round(32 * self._ui_scale)))

        style.configure(
            ".",
            background=self.COLORS["bg"],
            foreground=self.COLORS["text"],
            font=self.FONTS["base"],
        )
        style.configure("TFrame", background=self.COLORS["bg"])
        style.configure("TLabel", background=self.COLORS["bg"], foreground=self.COLORS["text"])
        if USE_FLAT_STUDY_UI:
            style.configure("TButton", borderwidth=0, relief="flat")

        style.configure("Title.TLabel", font=self.FONTS["title"])
        style.configure("Subtitle.TLabel", font=self.FONTS["subtitle"])
        style.configure("Muted.TLabel", foreground=self.COLORS["muted_text"], font=self.FONTS["small"])
        style.configure("Hero.TLabel", font=self.FONTS["hero"])

        # Instructions page: extra-large, scan-friendly text in a lab setting.
        style.configure(
            "InstructionsTitle.TLabel",
            font=self.FONTS["instructions_title"],
            background=self.COLORS["bg"],
        )
        style.configure(
            "InstructionsBody.TLabel",
            font=self.FONTS["instructions_body"],
            background=self.COLORS["bg"],
        )
        style.configure(
            "InstructionsFinal.TLabel",
            font=self.FONTS["instructions_body"],
            background=self.COLORS["bg"],
            foreground=self.COLORS["muted_text"],
        )
        style.configure(
            "Timeline.TLabel",
            font=self.FONTS["subtitle"],
            background=self.COLORS["bg"],
        )

        study_btn_w = max(11, int(round(13 * self._ui_scale)))
        flat_btn = (
            {"borderwidth": 0, "relief": "flat", "focuscolor": self.COLORS["button"]}
            if USE_FLAT_STUDY_UI
            else {}
        )

        style.configure(
            "Primary.TButton",
            font=self.FONTS["subtitle"],
            padding=(btn_pad_x, btn_pad_y),
            width=study_btn_w,
            background=self.COLORS["button"],
            foreground=self.COLORS["button_text"],
            **flat_btn,
        )
        primary_maps = (
            {
                "background": [
                    ("disabled", self.COLORS["button_disabled_bg"]),
                    ("pressed", "#365d9d"),
                    ("active", "#3f69b0"),
                    ("!disabled", self.COLORS["button"]),
                ],
                "foreground": [
                    ("disabled", self.COLORS["button_disabled_text"]),
                    ("!disabled", self.COLORS["button_text"]),
                ],
            }
            if USE_FLAT_STUDY_UI
            else {"background": [("active", "#3f69b0"), ("pressed", "#365d9d")]}
        )
        style.map("Primary.TButton", **primary_maps)

        style.configure(
            "Secondary.TButton",
            font=self.FONTS["subtitle"],
            padding=(sec_pad_x, sec_pad_y),
            width=study_btn_w,
            background=self.COLORS["button_secondary"],
            foreground=self.COLORS["button_secondary_text"],
            **{**flat_btn, "focuscolor": self.COLORS["button_secondary"]},
        )
        secondary_maps = (
            {
                "background": [
                    ("disabled", self.COLORS["button_disabled_bg"]),
                    ("pressed", "#cbd5e1"),
                    ("active", "#d1d5db"),
                    ("!disabled", self.COLORS["button_secondary"]),
                ],
                "foreground": [
                    ("disabled", self.COLORS["button_disabled_text"]),
                    ("!disabled", self.COLORS["button_secondary_text"]),
                ],
            }
            if USE_FLAT_STUDY_UI
            else {"background": [("active", "#d1d5db"), ("pressed", "#cbd5e1")]}
        )
        style.map("Secondary.TButton", **secondary_maps)

        # Extra-large Begin on instructions (easy to find in a study).
        style.configure(
            "Begin.TButton",
            font=self.FONTS["subtitle"],
            padding=(begin_pad_x, begin_pad_y),
            width=study_btn_w,
            background=self.COLORS["button"],
            foreground=self.COLORS["button_text"],
            **flat_btn,
        )
        style.map("Begin.TButton", **primary_maps)

        # Phase 1 Instructions: Back + Begin (extra-tappable for the lab; only used on that page).
        inst_nav_back_x = max(20, int(round(26 * self._ui_scale)))
        inst_nav_back_y = max(10, int(round(12 * self._ui_scale)))
        inst_nav_begin_x = max(24, int(round(32 * self._ui_scale)))
        inst_nav_begin_y = max(11, int(round(14 * self._ui_scale)))
        style.configure(
            "InstructionNavBack.TButton",
            font=self.FONTS["subtitle"],
            padding=(inst_nav_back_x, inst_nav_back_y),
            width=study_btn_w,
            background=self.COLORS["button_secondary"],
            foreground=self.COLORS["button_secondary_text"],
            **{**flat_btn, "focuscolor": self.COLORS["button_secondary"]},
        )
        style.map("InstructionNavBack.TButton", **secondary_maps)
        style.configure(
            "InstructionNavBegin.TButton",
            font=self.FONTS["subtitle"],
            padding=(inst_nav_begin_x, inst_nav_begin_y),
            width=study_btn_w,
            background=self.COLORS["button"],
            foreground=self.COLORS["button_text"],
            **flat_btn,
        )
        style.map("InstructionNavBegin.TButton", **primary_maps)

        # --- Legacy button look (revert: set USE_FLAT_STUDY_UI = False) ---
        # style.map("Primary.TButton", background=[("active", "#3f69b0"), ("pressed", "#365d9d")])
        # style.map("Secondary.TButton", background=[("active", "#d1d5db"), ("pressed", "#cbd5e1")])
        # (no disabled-state colors; default ttk faded blue on disabled primary buttons)

        # Rating: large numbers + strong selected state (one choice only).
        style.configure(
            "Scale.TRadiobutton",
            font=self.FONTS["rating_num"],
            padding=(rating_pad_x, rating_pad_y),
            background=self.COLORS["bg"],
            foreground=self.COLORS["text"],
        )
        style.map(
            "Scale.TRadiobutton",
            background=[
                ("selected", self.COLORS["button"]),
                ("active", "#dbe7ff"),
            ],
            foreground=[
                ("selected", self.COLORS["button_text"]),
                ("active", self.COLORS["text"]),
            ],
        )

        # ttk progress bar (used only when USE_FLAT_STUDY_UI is False).
        style.configure(
            "Timeline.Horizontal.TProgressbar",
            troughcolor=self.COLORS["progress_trough"],
            background=self.COLORS["button"],
            bordercolor=self.COLORS["progress_border"],
            lightcolor=self.COLORS["progress_trough"],
            darkcolor=self.COLORS["progress_trough"],
            thickness=bar_thickness,
            relief="flat",
        )
        # --- Legacy progress bar (revert: USE_FLAT_STUDY_UI = False) ---
        # troughcolor="#dde2ea", thickness=bar_thickness, no bordercolor/relief

        # Phase 2: clear color cues for Listen vs Record steps.
        style.configure("Phase2Listen.TFrame", background=self.COLORS["listen_bg"])
        style.configure("Phase2Record.TFrame", background=self.COLORS["record_bg"])
        style.configure(
            "Phase2Listen.Title.TLabel",
            background=self.COLORS["listen_bg"],
            foreground=self.COLORS["listen_text"],
            font=self.FONTS["title"],
        )
        style.configure(
            "Phase2Record.Title.TLabel",
            background=self.COLORS["record_bg"],
            foreground=self.COLORS["record_text"],
            font=self.FONTS["title"],
        )
        style.configure(
            "Phase2Listen.Subtitle.TLabel",
            background=self.COLORS["listen_bg"],
            foreground=self.COLORS["listen_muted_text"],
            font=self.FONTS["subtitle"],
        )
        style.configure(
            "Phase2Record.Subtitle.TLabel",
            background=self.COLORS["record_bg"],
            foreground=self.COLORS["record_muted_text"],
            font=self.FONTS["subtitle"],
        )

        # Demo navigation (top-right): keep it small and out of the way.
        demo_pad_x = max(4, int(round(6 * self._ui_scale)))
        demo_pad_y = max(2, int(round(4 * self._ui_scale)))
        style.configure(
            "Demo.TLabel",
            font=("TkDefaultFont", pt(11)),
            foreground=self.COLORS["muted_text"],
            background=self.COLORS["bg"],
        )
        style.configure(
            "Demo.TButton",
            font=("TkDefaultFont", pt(11)),
            padding=(demo_pad_x, demo_pad_y),
            width=5,
        )
        style.configure(
            "Demo.TCombobox",
            font=("TkDefaultFont", pt(11)),
            padding=(max(3, int(round(4 * self._ui_scale))), max(1, int(round(2 * self._ui_scale)))),
        )

    def apply_ui_scale(self) -> None:
        """
        Resize-friendly UI: scale fonts + control sizes when the window grows.

        Simple rule: compare current width to ~1000px and bump scale a bit for large windows.

        Responsiveness note:
        - Re-applying *every* ttk style on every tiny width change was making the UI feel slow.
        - We "quantize" the scale (steps of 0.05) so fonts only refresh when the size band really changes.
        - Wrap-length for instructions still updates when width changes noticeably (text reflow).
        """
        w = max(1, self.winfo_width())
        if w == 1:
            return

        raw_scale = max(0.95, min(1.45, w / 1000.0))
        quantized = round(raw_scale / 0.05) * 0.05
        scale_changed = (
            self._last_quantized_ui_scale is None
            or abs(quantized - self._last_quantized_ui_scale) >= 0.001
        )
        width_changed_for_wrap = abs(w - self._last_wrap_w) >= 14

        if not scale_changed and not width_changed_for_wrap:
            if self._last_scale_w != 0 and abs(w - self._last_scale_w) < 10:
                return

        self._last_scale_w = w

        if scale_changed:
            self._last_quantized_ui_scale = quantized
            self._ui_scale = quantized
            self.FONTS = self._fonts_for_scale(self._ui_scale)
            self._apply_ttk_styles()

            if self._main_container is not None:
                pad = max(16, int(round(28 * self._ui_scale)))
                self._main_container.configure(padding=pad)

        if width_changed_for_wrap:
            self._last_wrap_w = w

        if scale_changed or width_changed_for_wrap:
            trial = self.frames.get(TrialPage)
            if trial is not None and hasattr(trial, "on_ui_scale_changed"):
                trial.on_ui_scale_changed()

            inst = self.frames.get(InstructionsPage)
            if inst is not None and hasattr(inst, "on_ui_scale_changed"):
                inst.on_ui_scale_changed()

            title = self.frames.get(TitlePage)
            if title is not None and hasattr(title, "on_ui_scale_changed"):
                title.on_ui_scale_changed()

            phase2_inst = self.frames.get(Phase2InstructionsPage)
            if phase2_inst is not None and hasattr(phase2_inst, "on_ui_scale_changed"):
                phase2_inst.on_ui_scale_changed()

            p2_trial = self.frames.get(Phase2TrialPage)
            if p2_trial is not None and hasattr(p2_trial, "on_ui_scale_changed"):
                p2_trial.on_ui_scale_changed()

            phase3_inst = self.frames.get(Phase3InstructionsPage)
            if phase3_inst is not None and hasattr(phase3_inst, "on_ui_scale_changed"):
                phase3_inst.on_ui_scale_changed()

            p3_trial = self.frames.get(Phase3TrialPage)
            if p3_trial is not None and hasattr(p3_trial, "on_ui_scale_changed"):
                p3_trial.on_ui_scale_changed()

            visual_demo = self.frames.get(VisualDemoTrialPage)
            if visual_demo is not None and hasattr(visual_demo, "on_ui_scale_changed"):
                visual_demo.on_ui_scale_changed()

    def _schedule_apply_ui_scale(self, _event: tk.Event | None = None) -> None:
        """Debounce scale updates so resize stays smooth."""
        if self._scale_after_id is not None:
            try:
                self.after_cancel(self._scale_after_id)
            except Exception:
                pass
        self._scale_after_id = self.after(120, self._apply_ui_scale_debounced)

    def _apply_ui_scale_debounced(self) -> None:
        self._scale_after_id = None
        self.apply_ui_scale()

    def instruction_content_wrap(self) -> int:
        """Readable instruction line width (~86% of window, with side margins)."""
        w = max(600, self.winfo_width())
        margin = max(28, int(w * 0.07))
        return max(560, w - 2 * margin)

    def instruction_body_indent_px(self) -> int:
        """Horizontal inset for Phase 2/3 instruction body (title/footer stay full width)."""
        return max(28, int(round(36 * self._ui_scale)))

    def timeline_marker_canvas_height(self) -> int:
        """Marker band height (room for line + 'Audio starts here' label)."""
        if USE_FLAT_STUDY_UI:
            return max(28, int(round(32 * self._ui_scale)))
        return max(32, int(round(40 * self._ui_scale)))

    def __init__(self):
        super().__init__()

        # -----------------------------
        # Simple UI "theme" (readability)
        # -----------------------------
        # We keep this beginner-friendly: just a few consistent fonts, colors, and widget sizes.
        # The goal is to make everything easier to read and easier to click in a real study.
        self.COLORS = {
            "bg": "#f4f5f7",  # soft off-white
            "text": "#1f2937",  # dark gray text
            "muted_text": "#4b5563",
            "button": "#4a77c9",  # muted blue
            "button_text": "#ffffff",
            "button_secondary": "#e5e7eb",
            "button_secondary_text": "#111827",
            "button_disabled_bg": "#e5e7eb",
            "button_disabled_text": "#9ca3af",
            "progress_trough": "#e5e9f0",
            "progress_border": "#c4cad4",
            "rating_bg": "#e7edf7",
            # Phase 2/3 visual cue colors:
            # - listen_bg: participant should listen (exposure) — dark green
            # - record_bg: participant will be recorded (test) — dark red
            "listen_bg": "#166534",
            "listen_text": "#ffffff",
            "listen_muted_text": "#dcfce7",
            "record_bg": "#991b1b",
            "record_text": "#ffffff",
            "record_muted_text": "#fecaca",
        }

        # Font sizes are rebuilt when the window is resized (see apply_ui_scale).
        # We use a reference window width (~1000px) so fullscreen / large windows get bigger text.
        self._ui_scale: float = 1.0
        self._scale_after_id: str | None = None
        self._last_scale_w: int = 0
        self.FONTS = self._fonts_for_scale(1.0)
        self._main_container: ttk.Frame | None = None

        # Root window background (helps the whole app feel consistent).
        self.configure(background=self.COLORS["bg"])

        style = ttk.Style(self)
        self._ttk_style = style  # kept so apply_ui_scale can refresh ttk styles on resize
        # On macOS the default ttk theme can be a bit inconsistent with backgrounds.
        # "clam" tends to be clean and predictable.
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        # All ttk styles in one place so we can re-apply after resizing / fullscreen.
        self._apply_ttk_styles()

        self.title("Rhythm Study")
        self.geometry("1100x720")
        self.minsize(800, 560)

        # Audio playback state — initialized early so pygame can load in the background
        # while the rest of the UI is built (avoids the macOS rainbow spinner on startup).
        self._pygame = None
        self._mixer_ready = False
        self._loaded_music_path: Path | None = None
        self._audio_duration_cache: dict[str, float] = {}
        self._audio_warmup_started: bool = False
        self._timeline_tick_after: str | None = None
        self._timeline_start_after: str | None = None
        self._timeline_defer_after: str | None = None
        self._timeline_running = False
        self._timeline_gen: int = 0
        self._instruction_example_stop_after: str | None = None
        self._start_background_audio_warmup()

        # -----------------------------
        # Demo / developer navigation (dropdown)
        # -----------------------------
        # This is ONLY for presenting/testing. It does not replace the normal study flow.
        # It lets you jump directly to important screens without clicking through everything.
        self.demo_nav_var = tk.StringVar(value="")
        self.demo_nav_options: dict[str, dict] = {}

        # Compact top-right demo jump bar (for testing only).
        demo_nav = ttk.Frame(self, padding=(1, 1))
        demo_nav.grid(row=0, column=0, sticky="ne", padx=(0, 3), pady=(1, 0))

        ttk.Label(demo_nav, text="Demo:", style="Demo.TLabel").grid(
            row=0, column=0, padx=(0, 3), sticky="e"
        )

        self.demo_nav_combo = ttk.Combobox(
            demo_nav,
            textvariable=self.demo_nav_var,
            state="readonly",
            width=36,
            style="Demo.TCombobox",
        )
        self.demo_nav_combo.grid(row=0, column=1, padx=(0, 2))

        ttk.Button(
            demo_nav,
            text="Go",
            width=4,
            style="Demo.TButton",
            command=self.demo_nav_go,
        ).grid(row=0, column=2)

        # -----------------------------
        # Main page container
        # -----------------------------
        # Outer padding scales a bit with window size (see apply_ui_scale).
        pad = max(16, int(round(28 * self._ui_scale)))
        self._main_container = ttk.Frame(self, padding=pad)
        container = self._main_container
        container.grid(row=1, column=0, sticky="nsew")

        self.rowconfigure(0, weight=0)  # demo nav bar
        self.rowconfigure(1, weight=1)  # main content
        self.columnconfigure(0, weight=1)
        container.rowconfigure(0, weight=1)
        container.columnconfigure(0, weight=1)

        # Study flow + Phase 2/3 file paths must exist BEFORE we build pages:
        # The Phase 2/3 instruction pages read these in __init__.
        self.flow = self.build_study_flow()
        self.flow_index = 0
        self.phase = 1
        self.phase2_flow = self.build_phase2_flow()
        self.phase2_flow_index = 0
        self.phase3_flow = self.build_phase3_flow()
        self.phase3_flow_index = 0
        self.phase2_instruction_examples = self.find_phase2_instruction_examples()

        # Session recording folders (must exist before BioPage builds its entry field).
        base_data = Path(__file__).parent / "data"
        self.phase2_recordings_root = base_data / "phase_2_recordings"
        self.phase3_recordings_root = base_data / "phase_3_recordings"
        self.session_label_var = tk.StringVar(value="")
        self.study_day_var = tk.StringVar(value="Day 1")
        self.study_day = "Day 1"
        self._session_folder_name = ""
        self._session_storage_ready = False
        try:
            self.phase2_recordings_root.mkdir(parents=True, exist_ok=True)
            self.phase3_recordings_root.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass

        # Mic recording state — must exist before pages build (VisualDemo calls stop_timeline in __init__).
        self._rec_stream = None
        self._rec_frames: list = []
        self._rec_samplerate = 44100
        self._rec_channels = 1
        self._rec_output_path: Path | None = None
        self._rec_device_name: str = ""

        self.frames: dict[type[ttk.Frame], ttk.Frame] = {}
        # Page order (flow):
        # BioPage → TitlePage → InstructionsPage → (study flow) → Phase 2 → Phase 3 → End.
        for PageCls in (
            BioPage,
            TitlePage,
            InstructionsPage,
            TransitionPage,
            TrialPage,
            Phase2TitlePage,
            Phase2InstructionsPage,
            Phase2TrialPage,
            Phase3TitlePage,
            Phase3InstructionsPage,
            Phase3TrialPage,
            EndPage,
            VisualDemoTrialPage,
        ):
            frame = PageCls(parent=container, controller=self)
            self.frames[PageCls] = frame
            frame.grid(row=0, column=0, sticky="nsew")

        # Build the demo dropdown list now that flow + Phase 2 files are known.
        self.refresh_demo_nav_options()

        # Resize: avoid re-building every ttk style on tiny width jitter (that was causing lag).
        self._last_quantized_ui_scale: float | None = None
        self._last_wrap_w: int = 0

        # -----------------------------
        # Demo CSV saving (simple)
        # -----------------------------
        # Where the demo data is created:
        # - data/responses_demo.csv  → spreadsheet-friendly (Excel, Numbers, etc.)
        # - data/responses_demo_table.html  → same data as a simple styled table in your browser
        #
        # How it gets reset on each run:
        # - Every time the app starts, we overwrite the CSV and HTML for THIS session.
        base = Path(__file__).parent
        self.data_dir = base / "data"
        self.responses_csv_path = self.data_dir / "responses_demo.csv"
        self.responses_html_path = self.data_dir / "responses_demo_table.html"
        self._demo_session_id: str = ""
        self.reset_demo_csv()

        self.show_frame(BioPage)

        # After the first layout pass, scale fonts/padding for the real window size.
        # Fullscreen / large windows will automatically bump text + controls up (see apply_ui_scale).
        self.update_idletasks()
        self.apply_ui_scale()
        self.bind("<Configure>", self._schedule_apply_ui_scale, add="+")

    def reset_demo_csv(self) -> None:
        """
        Create/overwrite the demo CSV for THIS app run.

        This keeps the demo simple:
        - The CSV only contains responses from the current session.
        - Restarting the app wipes the previous demo file.
        """
        # One "session" per time you launch the app (good for lab demos and CSV sorting).
        self._demo_session_id = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.data_dir.mkdir(parents=True, exist_ok=True)
        try:
            with self.responses_csv_path.open("w", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                writer.writerow(
                    [
                        "session_id",
                        "phase",
                        "block_key",
                        "block_name",
                        "trial_number",
                        "trials_in_study",
                        "audio_file",
                        "rating_1_to_5",
                    ]
                )
            self._write_responses_html_table()
        except OSError as e:
            messagebox.showerror(
                "File error",
                f"Could not create/reset the demo CSV:\n{self.responses_csv_path}\n\n{e}",
            )

    def apply_study_day(self, day: str | None = None) -> None:
        """
        Lock in Day 1 or Day 2 and rebuild Phase 1/2/3 flows for that day.

        Day 1: Phase 1 = rhythm alone + 12/8 (selected R's only); Phase 2/3 = 12/8 only.
        Day 2: Phase 1 = 3/4 only (selected R's); Phase 2/3 = 3/4 only.
        """
        chosen = (day or self.study_day_var.get() or "Day 1").strip()
        if chosen not in ("Day 1", "Day 2"):
            chosen = "Day 1"
        self.study_day = chosen
        self.study_day_var.set(chosen)

        self.flow = self.build_study_flow(day=chosen)
        self.flow_index = 0
        self.phase2_flow = self.build_phase2_flow(day=chosen)
        self.phase2_flow_index = 0
        self.phase3_flow = self.build_phase3_flow(day=chosen)
        self.phase3_flow_index = 0
        self.refresh_demo_nav_options()
        print(f"[Study day] {chosen}")
        print(
            f"[Study day] Phase 1 trials: "
            f"{sum(1 for s in self.flow if s.get('kind') == 'trial')}"
        )
        print(
            f"[Study day] Phase 2 trials: "
            f"{sum(1 for s in self.phase2_flow if s.get('kind') == 'trial')}"
        )
        print(
            f"[Study day] Phase 3 trials: "
            f"{sum(1 for s in self.phase3_flow if s.get('kind') == 'trial')}"
        )

    def finalize_session_storage(self) -> None:
        """
        Set up this run's recording folders (call when leaving Participant Info).

        Layout:
          data/phase_2_recordings/{session_label}_Day1_{timestamp}/12-8/R1/*.wav
          data/phase_3_recordings/{session_label}_Day1_{timestamp}/12-8/R1/*.wav
        """
        day_tag = "Day1" if self.study_day == "Day 1" else "Day2"
        # Same day already has a session folder. A different day gets a new folder
        # so Day 1 and Day 2 recordings stay separate, and you can switch back.
        if self._session_storage_ready and f"_{day_tag}_" in self._session_folder_name:
            return

        # Apply Day 1 / Day 2 filters before the study starts (or before demo jumps).
        self.apply_study_day()

        label = sanitize_session_label(self.session_label_var.get())
        day_tag = "Day1" if self.study_day == "Day 1" else "Day2"
        stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        if label:
            folder_name = f"{label}_{day_tag}_{stamp}"
        else:
            folder_name = f"session_{day_tag}_{stamp}"
        self._session_folder_name = folder_name
        self._session_storage_ready = True
        self._demo_session_id = folder_name

        print(f"[Session] label={label or '(none)'} day={self.study_day} → {folder_name}")
        print(f"[Session] Phase 2 recordings → {self.phase2_recordings_root / folder_name}")
        print(f"[Session] Phase 3 recordings → {self.phase3_recordings_root / folder_name}")

    def ensure_session_storage(self) -> None:
        """Create session folders on first recording (or after Participant Info)."""
        if not self._session_storage_ready:
            self.finalize_session_storage()

    def phase2_recording_path(self, trial_state: dict, rep_index: int, repeats: int) -> Path:
        """Path for one Phase 2 test recording (creates rhythm subfolder as needed)."""
        self.ensure_session_storage()
        block = trial_state.get("meter_folder") or trial_state.get("block_label", "unknown")
        rid = trial_state.get("rhythm_id", "R?")
        session = self._session_folder_name
        folder = self.phase2_recordings_root / session / block / rid
        filename = f"{session}_Phase2_{block}_{rid}_RhythmAlone_{rep_index}of{repeats}.wav"
        return folder / filename

    def phase3_recording_path(self, trial_state: dict, rep_index: int, repeats: int) -> Path:
        """Path for one Phase 3 test recording (creates rhythm subfolder as needed)."""
        self.ensure_session_storage()
        block = trial_state.get("meter_folder") or trial_state.get("block_label", "unknown")
        rid = trial_state.get("rhythm_id", "R?")
        session = self._session_folder_name
        folder = self.phase3_recordings_root / session / block / rid
        filename = f"{session}_Phase3_{block}_{rid}_BeatAlone_{rep_index}of{repeats}.wav"
        return folder / filename

    def _write_responses_html_table(self) -> None:
        """
        Rebuild a simple HTML table that mirrors the CSV (easy to open after a run).

        Why HTML?
        - Excel can open CSV, but a browser shows a clear table without extra steps.
        - We keep this beginner-friendly: read the CSV, escape text, print rows.
        """
        try:
            rows: list[dict[str, str]] = []
            if self.responses_csv_path.exists():
                with self.responses_csv_path.open(newline="", encoding="utf-8") as f:
                    reader = csv.DictReader(f)
                    for row in reader:
                        # Skip completely empty lines
                        if not any((v or "").strip() for v in row.values()):
                            continue
                        rows.append({k: (v or "") for k, v in row.items()})

            if not rows:
                body = (
                    "<p class=\"note\">No responses yet. After you complete Phase 1 trials, "
                    "this table will list each saved rating.</p>"
                )
                table_html = ""
            else:
                headers = list(rows[0].keys())
                ths = "".join(f"<th>{html.escape(h)}</th>" for h in headers)
                trs = []
                for r in rows:
                    tds = "".join(
                        f"<td>{html.escape(str(r.get(h, '')))}</td>" for h in headers
                    )
                    trs.append(f"<tr>{tds}</tr>")
                table_html = (
                    f"<table><thead><tr>{ths}</tr></thead>"
                    f"<tbody>{''.join(trs)}</tbody></table>"
                )
                body = ""

            # Simple, calm “lab report” styling (self-contained file).
            page = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>Rhythm study — demo responses</title>
  <style>
    body {{ font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
            background: #f4f5f7; color: #1f2937; margin: 0; padding: 24px; }}
    h1 {{ font-size: 1.25rem; margin: 0 0 8px 0; }}
    p.meta {{ color: #4b5563; font-size: 0.95rem; margin: 0 0 20px 0; }}
    p.note {{ color: #4b5563; max-width: 720px; line-height: 1.5; }}
    table {{ border-collapse: collapse; width: 100%; max-width: 960px;
             background: #fff; box-shadow: 0 1px 3px rgba(0,0,0,0.08); }}
    th, td {{ border: 1px solid #e5e7eb; padding: 10px 12px; text-align: left; }}
    th {{ background: #4a77c9; color: #fff; font-weight: 600; }}
    tr:nth-child(even) td {{ background: #f9fafb; }}
  </style>
</head>
<body>
  <h1>Demo responses (Phase 1)</h1>
  <p class="meta">Session: {html.escape(self._demo_session_id)} &middot; Open this file in a browser to view the table.</p>
  {body}
  {table_html}
</body>
</html>
"""
            with self.responses_html_path.open("w", encoding="utf-8") as out:
                out.write(page)
        except OSError:
            # Don't pop up a box on every write; saving CSV already warns on failure.
            pass

    def append_demo_response_row(self, state: dict, rating: int) -> None:
        """
        How one response row is appended:
        - We open the CSV in append mode ('a') and write one row per trial.
        - We then refresh the HTML table so it always matches the CSV.
        """
        audio_filename = state["file_path"].name if state.get("file_path") else ""
        try:
            with self.responses_csv_path.open("a", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                writer.writerow(
                    [
                        self._demo_session_id,
                        "1",
                        state.get("block_key", ""),
                        state.get("block_name", ""),
                        state.get("overall_trial_num", ""),
                        state.get("total_trials", ""),
                        audio_filename,
                        rating,
                    ]
                )
            self._write_responses_html_table()
        except OSError as e:
            messagebox.showerror(
                "File error",
                f"Could not save your response to:\n{self.responses_csv_path}\n\n{e}",
            )

    def show_frame(self, page_class: type[ttk.Frame]) -> None:
        """Raise the requested page to the front."""
        frame = self.frames[page_class]
        frame.tkraise()
        # Optional: pages can warm audio / preload when they become visible (after layout paints).
        shown = getattr(frame, "on_page_shown", None)
        if callable(shown):
            self.after_idle(shown)

    def scan_audio_files(self, folder: Path) -> list[Path]:
        """
        Scan a folder for audio files.

        How this works:
        - We only look for common audio extensions (.mp3 and .wav) for this prototype.
        - If a folder doesn't exist yet, we treat it as empty.
        - We sort results so the trial order is predictable.
        """
        if not folder.exists():
            return []

        files: list[Path] = []
        for ext in (".mp3", ".wav"):
            files.extend(folder.glob(f"*{ext}"))
        return sorted(files, key=lambda p: p.name.lower())

    def _phase1_keep_file(self, path: Path) -> bool:
        """12/8 and 3/4 Phase 1 trials keep R1, R3, R5, R6, R8, R10, R12."""
        rid = extract_rhythm_id(path)
        return rid in PHASE1_INCLUDED_RHYTHMS if rid else False

    def build_study_flow(self, day: str = "Day 1") -> list[dict]:
        """
        Create the Phase 1 block/trial sequence for Day 1 or Day 2.

        Day 1: every rhythm-alone file, then the 7 selected 12/8 rhythms.
        Day 2: the 7 selected 3/4 rhythms only (no rhythm-alone block).
        """
        base = Path(__file__).parent
        audio_dir = base / "audio"

        if day == "Day 2":
            blocks = [
                {
                    "key": "three_four",
                    "name": "Block 1: Rhythm with 3/4 context",
                    "folder": audio_dir / "three_four",
                    "transition": None,
                },
            ]
        else:
            blocks = [
                {
                    "key": "rhythm_alone",
                    "name": "Block 1: Rhythm alone",
                    "folder": audio_dir / "rhythm_alone",
                    "transition": None,
                },
                {
                    "key": "twelve_eight",
                    "name": "Block 2: Rhythm with 12/8 context",
                    "folder": audio_dir / "twelve_eight",
                    "transition": "Next section: rhythms with 12/8 context",
                },
            ]

        for block in blocks:
            files = self.scan_audio_files(block["folder"])
            if block["key"] == "rhythm_alone":
                block["files"] = files
            else:
                block["files"] = [p for p in files if self._phase1_keep_file(p)]

        total_trials = sum(len(block["files"]) for block in blocks)

        flow: list[dict] = []
        overall_trial_num = 0

        for i, block in enumerate(blocks):
            if i > 0 and block.get("transition"):
                flow.append({"kind": "transition", "title": block["transition"]})

            for path in block["files"]:
                overall_trial_num += 1
                flow.append(
                    {
                        "kind": "trial",
                        "block_key": block["key"],
                        "block_name": block["name"],
                        "overall_trial_num": overall_trial_num,
                        "total_trials": total_trials,
                        "file_path": path,
                    }
                )

        if total_trials == 0:
            flow.append(
                {
                    "kind": "trial",
                    "block_key": "none",
                    "block_name": "No audio files found",
                    "overall_trial_num": 0,
                    "total_trials": 0,
                    "file_path": None,
                }
            )

        return flow

    # -----------------------------
    # Demo navigation helpers
    # -----------------------------
    def _label_for_phase1_state(self, state: dict) -> str:
        """Make a human-readable label for a Phase 1 trial/transition."""
        if state["kind"] == "transition":
            return f"Phase 1 - Transition - {state.get('title', '')}"

        key = state.get("block_key", "")
        pretty_block = {
            "rhythm_alone": "Rhythm alone",
            "twelve_eight": "12/8",
            "three_four": "3/4",
        }.get(key, key)
        file_path = state.get("file_path")
        name = file_path.stem if file_path else "(no file)"
        return f"Phase 1 - {pretty_block} - {name}"

    def _label_for_phase23_trial(self, phase_num: int, state: dict) -> str:
        label = (
            f"Phase {phase_num} - {state.get('block_label', '?')} - "
            f"{state.get('rhythm_id', '?')}"
        )
        if phase_num == 2 and not state.get("test_file"):
            label += " (record pending)"
        return label

    def refresh_demo_nav_options(self) -> None:
        """
        Populate the demo navigation dropdown.

        - Phase 1 flow from audio folders.
        - Phase 2 / 3: one jump target per rhythm (starts at rep 1/4).
        """
        options: dict[str, dict] = {}

        options["Participant Info"] = {"kind": "frame", "frame": BioPage}
        options["Study Title"] = {"kind": "frame", "frame": TitlePage}
        options["Instructions (Phase 1)"] = {"kind": "frame", "frame": InstructionsPage}

        for idx, state in enumerate(self.flow):
            label = self._label_for_phase1_state(state)
            if label in options:
                label = f"{label} (#{idx + 1})"
            options[label] = {"kind": "phase1_flow", "index": idx}

        options["Phase 2 - Title"] = {"kind": "frame", "frame": Phase2TitlePage}
        options["Phase 2 - Instructions"] = {"kind": "frame", "frame": Phase2InstructionsPage}

        for idx, state in enumerate(self.phase2_flow):
            if state["kind"] != "trial":
                continue
            label = self._label_for_phase23_trial(2, state)
            if label in options:
                label = f"{label} (#{idx + 1})"
            options[label] = {"kind": "phase2_flow", "index": idx}

        options["Phase 3 - Title"] = {"kind": "frame", "frame": Phase3TitlePage}
        options["Phase 3 - Instructions"] = {"kind": "frame", "frame": Phase3InstructionsPage}

        for idx, state in enumerate(self.phase3_flow):
            if state["kind"] != "trial":
                continue
            label = self._label_for_phase23_trial(3, state)
            if label in options:
                label = f"{label} (#{idx + 1})"
            options[label] = {"kind": "phase3_flow", "index": idx}

        options["End / Thank you"] = {"kind": "frame", "frame": EndPage}
        options["Visual demo (study look, 12/8 R1, no record)"] = {
            "kind": "frame",
            "frame": VisualDemoTrialPage,
        }

        self.demo_nav_options = options
        labels = list(options.keys())
        self.demo_nav_combo.configure(values=labels)

        if not self.demo_nav_var.get() and labels:
            self.demo_nav_var.set(labels[0])

    def demo_nav_go(self) -> None:
        """
        Jump to the selected page (demo/testing only).

        This does NOT change how the real study is supposed to run; it just sets the screen.
        """
        label = self.demo_nav_var.get()
        choice = self.demo_nav_options.get(label)
        if not choice:
            return

        # Stop any timeline playback when jumping around.
        try:
            self.stop_timeline_playback()
        except Exception:
            pass

        if not self._session_storage_ready:
            self.finalize_session_storage()

        kind = choice["kind"]
        if kind == "frame":
            frame_cls = choice["frame"]
            if frame_cls is VisualDemoTrialPage:
                self.frames[VisualDemoTrialPage].reset_demo()
            self.show_frame(frame_cls)
            return

        if kind == "phase1_flow":
            self.phase = 1
            self.flow_index = int(choice["index"])
            self.show_current_state()
            return

        if kind == "phase2_flow":
            self.phase = 2
            self.phase2_flow_index = int(choice["index"])
            self.show_phase2_current_state()
            return

        if kind == "phase3_flow":
            self.phase = 3
            self.phase3_flow_index = int(choice["index"])
            self.show_phase3_current_state()
            return

    def _pick_r1_file(self, folder: Path) -> Path | None:
        """
        Helper: pick an audio file from a folder.

        Search order (most → least specific):
          1) "*R1.mp3" (exact filename suffix)
          2) any audio file whose name contains "R1" (case-insensitive)
          3) the first .mp3 / .wav file in the folder (flexible fallback so
             folders like audio/beat_alone that hold a single clip still work)
        Returns None only if the folder is missing or empty.
        """
        if not folder.exists():
            return None

        matches = sorted(folder.glob("*R1.mp3"), key=lambda p: p.name.lower())
        if matches:
            return matches[0]

        any_audio = self.scan_audio_files(folder)
        if not any_audio:
            return None

        any_r1 = [p for p in any_audio if "r1" in p.name.lower()]
        if any_r1:
            return any_r1[0]

        # Fallback: just use the first audio file in the folder.
        return any_audio[0]

    def _index_rhythm_alone_files(self, folder: Path) -> dict[str, Path]:
        """Map rhythm id (R1, R3, …) → rhythm_alone file."""
        out: dict[str, Path] = {}
        for path in self.scan_audio_files(folder):
            rid = extract_rhythm_id(path)
            if rid:
                out[rid] = path
        return out

    def _pick_beat_alone_for_meter(self, block_key: str) -> Path | None:
        """Pick the beat-only clip that matches 12/8 or 3/4."""
        folder = Path(__file__).parent / "audio" / "beat_alone"
        files = self.scan_audio_files(folder)
        if not files:
            return None

        if block_key == "twelve_eight":
            for path in files:
                name = path.name.lower()
                if "12-8" in name or "12/8" in name:
                    return path
        elif block_key == "three_four":
            for path in files:
                name = path.name.lower()
                if "3-4" in name or "3/4" in name:
                    return path

        return files[0]

    def _default_instruction_exposure(self) -> Path | None:
        """Listening clip for instruction preload (matches today's meter)."""
        audio_dir = Path(__file__).parent / "audio"
        if getattr(self, "study_day", "Day 1") == "Day 2":
            return self._pick_r1_file(audio_dir / "three_four")
        return self._pick_r1_file(audio_dir / "twelve_eight")

    def build_phase2_flow(self, day: str = "Day 1") -> list[dict]:
        """
        Phase 2 trials: listen (rhythm + beat) then reproduce beat (rhythm alone).

        Day 1 → 12/8 exposures only (12 trials). Day 2 → 3/4 only (12 trials).
        If rhythm_alone is missing for an R number, listen still runs; record is disabled.
        """
        audio_dir = Path(__file__).parent / "audio"
        rhythm_alone = self._index_rhythm_alone_files(audio_dir / "rhythm_alone")

        if day == "Day 2":
            blocks = [
                {
                    "key": "three_four",
                    "label": "3/4",
                    "meter_folder": "3-4",
                    "folder": audio_dir / "three_four",
                    "transition": None,
                },
            ]
        else:
            blocks = [
                {
                    "key": "twelve_eight",
                    "label": "12/8",
                    "meter_folder": "12-8",
                    "folder": audio_dir / "twelve_eight",
                    "transition": None,
                },
            ]

        flow: list[dict] = []
        trial_num = 0
        pending_record = 0

        for i, block in enumerate(blocks):
            if i > 0 and block.get("transition"):
                flow.append({"kind": "transition", "title": block["transition"]})

            for exposure in self.scan_audio_files(block["folder"]):
                rid = extract_rhythm_id(exposure)
                test = rhythm_alone.get(rid) if rid else None
                if test is None:
                    pending_record += 1

                trial_num += 1
                flow.append(
                    {
                        "kind": "trial",
                        "block_key": block["key"],
                        "block_label": block["label"],
                        "meter_folder": block["meter_folder"],
                        "rhythm_id": rid,
                        "overall_trial_num": trial_num,
                        "exposure_file": exposure,
                        "test_file": test,
                    }
                )

        for entry in flow:
            if entry["kind"] == "trial":
                entry["total_trials"] = trial_num

        exposure_rids: set[str] = set()
        for block in blocks:
            for exposure in self.scan_audio_files(block["folder"]):
                rid = extract_rhythm_id(exposure)
                if rid:
                    exposure_rids.add(rid)
        missing_alone = sorted(
            exposure_rids - set(rhythm_alone.keys()),
            key=lambda r: int(r[1:]) if r[1:].isdigit() else 0,
        )
        if missing_alone:
            print(
                f"[Phase 2] {pending_record} trial(s) missing rhythm_alone audio "
                f"({', '.join(missing_alone)}) — listen works; record step disabled until added"
            )

        print(f"[Phase 2] built {trial_num} rhythm trials ({day})")
        return flow

    def build_phase3_flow(self, day: str = "Day 1") -> list[dict]:
        """
        Phase 3 trials: listen (rhythm + beat) then reproduce rhythm (beat alone).

        Day 1 → 12/8 only (12 trials). Day 2 → 3/4 only (12 trials).
        """
        audio_dir = Path(__file__).parent / "audio"

        if day == "Day 2":
            blocks = [
                {
                    "key": "three_four",
                    "label": "3/4",
                    "meter_folder": "3-4",
                    "folder": audio_dir / "three_four",
                    "transition": None,
                },
            ]
        else:
            blocks = [
                {
                    "key": "twelve_eight",
                    "label": "12/8",
                    "meter_folder": "12-8",
                    "folder": audio_dir / "twelve_eight",
                    "transition": None,
                },
            ]

        flow: list[dict] = []
        trial_num = 0

        for i, block in enumerate(blocks):
            beat_test = self._pick_beat_alone_for_meter(block["key"])
            if beat_test is None:
                print(f"[Phase 3] no beat_alone file for {block['label']}; skipping block")
                continue

            if i > 0 and block.get("transition"):
                flow.append({"kind": "transition", "title": block["transition"]})

            for exposure in self.scan_audio_files(block["folder"]):
                rid = extract_rhythm_id(exposure) or "?"
                trial_num += 1
                flow.append(
                    {
                        "kind": "trial",
                        "block_key": block["key"],
                        "block_label": block["label"],
                        "meter_folder": block["meter_folder"],
                        "rhythm_id": rid,
                        "overall_trial_num": trial_num,
                        "exposure_file": exposure,
                        "test_file": beat_test,
                    }
                )

        for entry in flow:
            if entry["kind"] == "trial":
                entry["total_trials"] = trial_num

        print(f"[Phase 3] built {trial_num} rhythm trials ({day})")
        return flow

    def find_phase2_instruction_examples(self) -> dict[str, Path | None]:
        """
        Optional example sounds for the Phase 2 instructions screen only.

        Put one audio file (.mp3 or .wav) in each folder next to main.py:
          beat_rhythm_example/ — beat + rhythm together (what they hear first in trials)
          beat_example/        — steady beat only
          rhythm_example/      — rhythm pattern example

        These folders are NOT scanned for the real study trials.
        """
        base = Path(__file__).parent

        def first_audio(folder_name: str) -> Path | None:
            folder = base / folder_name
            if not folder.exists():
                return None
            files = self.scan_audio_files(folder)
            return files[0] if files else None

        return {
            "beat_rhythm": first_audio("beat_rhythm_example"),
            "beat": first_audio("beat_example"),
            "rhythm": first_audio("rhythm_example"),
        }


    def start_study(self) -> None:
        """Start the flow from the first state."""
        self.flow_index = 0
        self.show_current_state()

    def show_current_state(self) -> None:
        """Display the current state (transition or trial) based on flow_index."""
        state = self.flow[self.flow_index]

        if state["kind"] == "transition":
            page = self.frames[TransitionPage]
            page.set_message(state["title"])
            self.show_frame(TransitionPage)
            return

        page = self.frames[TrialPage]
        page.load_trial(state)
        self.show_frame(TrialPage)

    def next_state(self, rating: int | None = None) -> None:
        """
        Move to the next screen in the flow.

        Demo saving:
        - Transition pages do not save anything.
        - Only real trial pages (with an audio file) save one CSV row.
        """
        state = self.flow[self.flow_index]
        if state["kind"] == "trial":
            # Requirement: If no rating is selected yet, do not move forward.
            if rating is None or rating == 0:
                messagebox.showwarning("Select a rating", "Please select a rating (1–5) before continuing.")
                return

            file_name = state["file_path"].name if state["file_path"] else "(no file)"
            print(
                f"[DEBUG] rating={rating} block={state['block_key']} "
                f"trial={state['overall_trial_num']}/{state['total_trials']} file={file_name}"
            )

            # Save one row only for real trials (ones that actually have an audio file).
            if state.get("file_path") is not None:
                self.append_demo_response_row(state, rating)

        self.flow_index += 1
        if self.flow_index >= len(self.flow):
            # Phase 1 finished → begin Phase 2.
            self.phase = 2
            self.show_frame(Phase2TitlePage)
            return

        self.show_current_state()

    def on_transition_next(self) -> None:
        """Advance past a between-block transition screen (Phase 1, 2, or 3)."""
        if self.phase == 1:
            self.flow_index += 1
            if self.flow_index >= len(self.flow):
                self.phase = 2
                self.show_frame(Phase2TitlePage)
                return
            self.show_current_state()
            return

        if self.phase == 2:
            self.phase2_flow_index += 1
            self.show_phase2_current_state()
            return

        if self.phase == 3:
            self.phase3_flow_index += 1
            self.show_phase3_current_state()

    def show_phase2_current_state(self) -> None:
        """Show the Phase 2 trial or transition at phase2_flow_index."""
        if self.phase2_flow_index >= len(self.phase2_flow):
            self.show_frame(Phase3TitlePage)
            return

        state = self.phase2_flow[self.phase2_flow_index]
        if state["kind"] == "transition":
            page = self.frames[TransitionPage]
            page.set_message(state["title"])
            self.show_frame(TransitionPage)
            return

        page = self.frames[Phase2TrialPage]
        page.start_trial(
            exposure_file=state["exposure_file"],
            test_file=state["test_file"],
            trial_state=state,
        )
        self.show_frame(Phase2TrialPage)

    def show_phase3_current_state(self) -> None:
        """Show the Phase 3 trial or transition at phase3_flow_index."""
        if self.phase3_flow_index >= len(self.phase3_flow):
            self.show_frame(EndPage)
            return

        state = self.phase3_flow[self.phase3_flow_index]
        if state["kind"] == "transition":
            page = self.frames[TransitionPage]
            page.set_message(state["title"])
            self.show_frame(TransitionPage)
            return

        page = self.frames[Phase3TrialPage]
        page.start_trial(
            exposure_file=state["exposure_file"],
            test_file=state["test_file"],
            trial_state=state,
        )
        self.show_frame(Phase3TrialPage)

    def start_phase2(self) -> None:
        """Begin Phase 2 from the first rhythm trial."""
        self.phase = 2
        self.phase2_flow_index = 0
        self.show_phase2_current_state()

    def finish_phase2_trial(self) -> None:
        """Finished 4/4 for one Phase 2 rhythm → next rhythm or Phase 3."""
        self.phase2_flow_index += 1
        self.show_phase2_current_state()

    def start_phase3(self) -> None:
        """Begin Phase 3 from the first rhythm trial."""
        self.phase = 3
        self.phase3_flow_index = 0
        self.show_phase3_current_state()

    def finish_phase3_trial(self) -> None:
        """Finished 4/4 for one Phase 3 rhythm → next rhythm or end."""
        self.phase3_flow_index += 1
        self.show_phase3_current_state()

    def visual_demo_audio_files(self) -> tuple[Path | None, Path | None]:
        """12/8 R1 listen + rhythm-alone clips for the visual demo page."""
        audio_dir = Path(__file__).parent / "audio"
        exposure = self._pick_r1_file(audio_dir / "twelve_eight")
        alone = self._index_rhythm_alone_files(audio_dir / "rhythm_alone").get("R1")
        return exposure, alone

    def start_visual_demo(self) -> None:
        """Open the participant-facing visual demo (playback only, no recording)."""
        page = self.frames[VisualDemoTrialPage]
        page.reset_demo()
        self.show_frame(VisualDemoTrialPage)

    def _play_audio_file_now(self, file_path: Path) -> None:
        """Play immediately; caller must ensure mixer is ready."""
        try:
            self._pygame.mixer.music.stop()
            if self._loaded_music_path != file_path:
                self._pygame.mixer.music.load(str(file_path))
                self._loaded_music_path = file_path
            self._pygame.mixer.music.play()
        except Exception as e:  # noqa: BLE001 - beginner-friendly, show message
            messagebox.showerror("Audio error", f"Could not play audio:\n{e}")

    def play_audio_file(self, file_path: Path | None) -> None:
        """
        Play the given audio file (wav/mp3) using pygame.

        Why pygame?
        - It is simple to use.
        - It supports common formats like .wav and (often) .mp3.
        - Playback is non-blocking (the UI won't freeze while audio plays).
        """
        if file_path is None:
            messagebox.showinfo("No audio file", "No audio file is available for this trial.")
            return

        if not file_path.exists():
            messagebox.showerror("File not found", f"Could not find:\n{file_path}")
            return

        self._when_mixer_ready(lambda: self._play_audio_file_now(file_path))

    def play_instruction_audio_example(self, file_path: Path) -> None:
        """Play a short preview clip (Phase 2/3 instructions page only)."""
        self.stop_timeline_playback()

        def play_and_schedule_stop() -> None:
            self._play_audio_file_now(file_path)
            ms = int(_INSTRUCTION_EXAMPLE_PREVIEW_SEC * 1000)
            self._instruction_example_stop_after = self.after(
                ms, self._stop_instruction_audio_preview
            )

        self._when_mixer_ready(play_and_schedule_stop)

    def _stop_instruction_audio_preview(self) -> None:
        self._instruction_example_stop_after = None
        if self._pygame is not None and self._mixer_ready:
            try:
                self._pygame.mixer.music.stop()
            except Exception:
                pass

    def warm_audio_engine(self) -> None:
        """
        Kick off pygame.mixer warmup if it has not started yet.

        Safe to call from page on_page_shown handlers — never imports pygame on the
        Tk main thread (that is what causes the macOS rainbow spinner).
        """
        self._start_background_audio_warmup()

    def _when_mixer_ready(
        self,
        callback: Callable[[], None],
        *,
        poll_ms: int = 100,
        retries_left: int = 600,
    ) -> None:
        """
        Run callback once pygame.mixer is ready, polling via after().

        Never blocks the Tk event loop — keeps the UI responsive while pygame loads
        in the background thread (Gatekeeper scan on macOS can take a while).
        """
        if self._mixer_ready and self._pygame is not None:
            callback()
            return

        if not self._audio_warmup_started:
            self._start_background_audio_warmup()

        if retries_left <= 0:
            if self._ensure_pygame_and_mixer_ready(allow_main_thread_fallback=True):
                callback()
            else:
                messagebox.showerror(
                    "Audio error",
                    "Audio engine did not start in time.\n\nTry waiting a moment and click again.",
                )
            return

        self.after(
            poll_ms,
            lambda: self._when_mixer_ready(
                callback, poll_ms=poll_ms, retries_left=retries_left - 1
            ),
        )

    def _start_background_audio_warmup(self) -> None:
        """
        Warm pygame.mixer in a background daemon thread at app launch.

        Why a thread:
        - On macOS, the first `import pygame` can trigger a Gatekeeper notarization
          check on SDL/SDL_mixer dylibs which freezes the main thread for many seconds
          (the rainbow spinner). Doing it in a daemon thread keeps Tk's main loop
          running, so the UI stays responsive and the first Play has nothing to wait for.

        Why only mixer (not pygame.init()):
        - We don't use pygame's video/event system (Tkinter handles UI). Calling
          pygame.init() on macOS touches Cocoa, which is main-thread-only and adds
          startup latency. Mixer alone is thread-safe and is all we need.
        """
        if self._audio_warmup_started:
            return
        self._audio_warmup_started = True

        def _worker() -> None:
            try:
                import pygame  # type: ignore
                self._pygame = pygame
                try:
                    pygame.mixer.pre_init(frequency=44100, size=-16, channels=2, buffer=512)
                except Exception:
                    pass
                try:
                    if not pygame.mixer.get_init():
                        pygame.mixer.init(frequency=44100, size=-16, channels=2, buffer=512)
                    self._mixer_ready = True
                except Exception as e:
                    self._mixer_ready = False
                    err_text = str(e)
                    # Show on the Tk main thread (don't fail silently).
                    self.after(
                        0,
                        lambda msg=err_text: messagebox.showerror(
                            "Audio error",
                            "Could not initialize the audio mixer (pygame).\n\n"
                            f"{msg}\n\n"
                            "Play will not work until this is fixed.",
                        ),
                    )
            except Exception as e:
                self._pygame = None
                self._mixer_ready = False
                err_text = str(e)
                self.after(
                    0,
                    lambda msg=err_text: messagebox.showerror(
                        "Audio error",
                        "Could not load pygame for audio playback.\n\n"
                        f"{msg}",
                    ),
                )

        threading.Thread(target=_worker, name="audio-warmup", daemon=True).start()

    def _ensure_pygame_and_mixer_ready(self, *, allow_main_thread_fallback: bool = False) -> bool:
        """
        Return True when pygame.mixer is ready to use.

        By default this does NOT import pygame on the Tk main thread if background
        warmup is already running — use _when_mixer_ready() for non-blocking waits.
        """
        if self._mixer_ready and self._pygame is not None:
            return True

        if self._pygame is None and self._audio_warmup_started and not allow_main_thread_fallback:
            return False

        if self._pygame is None:
            try:
                import pygame  # type: ignore
            except ModuleNotFoundError:
                messagebox.showerror(
                    "Missing dependency: pygame",
                    "Audio playback needs the 'pygame' library.\n\n"
                    "Install it with:\n"
                    "  pip install pygame\n\n"
                    "Then run the app again.",
                )
                return False
            self._pygame = pygame

        try:
            if self._pygame.mixer.get_init():
                self._mixer_ready = True
                return True
        except Exception:
            pass

        if not self._mixer_ready:
            try:
                self._pygame.mixer.pre_init(frequency=44100, size=-16, channels=2, buffer=512)
                self._pygame.mixer.init(frequency=44100, size=-16, channels=2, buffer=512)
            except Exception as e:  # noqa: BLE001 - show message
                messagebox.showerror("Audio error", f"Could not initialize audio:\n{e}")
                return False
            self._mixer_ready = True

        return True

    def get_audio_duration_seconds(self, file_path: Path) -> float:
        """
        Get the audio duration in seconds (beginner-friendly).

        - For .wav files, we use the built-in 'wave' module (reliable and fast).
        - For .mp3 and other compressed formats we *do not* call pygame.mixer.Sound() here.

        Why skip pygame.mixer.Sound() on the main thread?
        - Sound() decodes the whole file just to read duration. That can freeze the UI for
          noticeable time (the "sometimes laggy, sometimes fine" feeling), because Tkinter only
          stays responsive while the main loop is free to process events.
        - music.load() is still needed to play; we keep that in a short deferred step (after(1))
          so the Play button can repaint first.

        For compressed files we use a simple default length so the timeline stays usable.
        """
        try:
            key = str(file_path.resolve())
        except Exception:
            key = str(file_path)
        if key in self._audio_duration_cache:
            return self._audio_duration_cache[key]

        if file_path.suffix.lower() == ".wav":
            try:
                with wave.open(str(file_path), "rb") as wf:
                    frames = wf.getnframes()
                    rate = wf.getframerate()
                    if rate <= 0:
                        self._audio_duration_cache[key] = 0.0
                        return 0.0
                    dur = frames / float(rate)
                    self._audio_duration_cache[key] = dur
                    return dur
            except Exception:
                self._audio_duration_cache[key] = 0.0
                return 0.0

        # For MP3, use mutagen (fast metadata parsing; does NOT decode full audio).
        if file_path.suffix.lower() == ".mp3":
            try:
                from mutagen.mp3 import MP3  # type: ignore

                info = MP3(str(file_path)).info
                length = float(getattr(info, "length", 0.0))
                out = max(0.0, length)
                self._audio_duration_cache[key] = out
                return out
            except Exception:
                # If mutagen isn't available for some reason, fall back to a safe estimate.
                self._audio_duration_cache[key] = _DEFAULT_COMPRESS_DURATION_SEC
                return _DEFAULT_COMPRESS_DURATION_SEC

        self._audio_duration_cache[key] = _DEFAULT_COMPRESS_DURATION_SEC
        return _DEFAULT_COMPRESS_DURATION_SEC

    def stop_timeline_playback(self) -> None:
        """Stop any pending delay/timeline updates and stop audio."""
        # Invalidate any in-flight "Play" handoff scheduled with after(...).
        # This was a subtle lag source: a second Play could queue duplicate timelines.
        self._timeline_gen += 1

        if self._instruction_example_stop_after is not None:
            try:
                self.after_cancel(self._instruction_example_stop_after)
            except Exception:
                pass
            self._instruction_example_stop_after = None

        if self._timeline_defer_after is not None:
            try:
                self.after_cancel(self._timeline_defer_after)
            except Exception:
                pass
            self._timeline_defer_after = None

        if self._timeline_tick_after is not None:
            try:
                self.after_cancel(self._timeline_tick_after)
            except Exception:
                pass
            self._timeline_tick_after = None

        if self._timeline_start_after is not None:
            try:
                self.after_cancel(self._timeline_start_after)
            except Exception:
                pass
            self._timeline_start_after = None

        self._timeline_running = False

        if self._pygame is not None and self._mixer_ready:
            try:
                self._pygame.mixer.music.stop()
            except Exception:
                pass

        # If audio/timeline stops, stop any active recording as well.
        self.stop_recording_if_active()

        # (Audio loading is done on the main thread for stability; no queue polling.)

    # -----------------------------
    # Recording helpers (Phase 2 demo)
    # -----------------------------
    def _list_input_devices_for_debug(self) -> list[str]:
        """Human-readable list of input devices (for errors / debugging)."""
        try:
            import sounddevice as sd  # type: ignore

            lines: list[str] = []
            for i, d in enumerate(sd.query_devices()):
                max_in = int(d.get("max_input_channels", 0) or 0)
                if max_in <= 0:
                    continue
                lines.append(f"  [{i}] {d.get('name', '?')}")
            return lines
        except Exception:
            return []

    def _select_builtin_microphone_index(self) -> tuple[int | None, str]:
        """
        Pick the Mac built-in microphone, not Bluetooth headphones/earbuds.

        Returns (device_index, display_name). index is None if no suitable device found.
        """
        try:
            import sounddevice as sd  # type: ignore
        except ModuleNotFoundError:
            return None, ""

        # Names that usually mean "not the laptop mic" (case-insensitive substring match).
        exclude_substrings = (
            "airpods",
            "airpod",
            "beats",
            "bluetooth",
            "headphone",
            "headset",
            "earbud",
            "buds",
            "wh-1000",
            "sony",
            "bose",
            "jabra",
            "logitech g",
            "usb audio",
            "external",
            "teams",
            "zoom",
            "display audio",  # monitor / HDMI audio in
        )

        prefer_substrings = (
            "macbook",
            "imac",
            "mac mini",
            "mac studio",
            "mac pro",
            "built-in",
            "built in",
        )

        candidates: list[tuple[int, str, int]] = []  # (index, name, score)

        for i, d in enumerate(sd.query_devices()):
            name = str(d.get("name", ""))
            name_lower = name.lower()
            max_in = int(d.get("max_input_channels", 0) or 0)
            if max_in <= 0:
                continue

            if any(x in name_lower for x in exclude_substrings):
                continue

            score = 0
            if "microphone" in name_lower or "mic" in name_lower:
                score += 2
            if any(x in name_lower for x in prefer_substrings):
                score += 10
            if "macbook" in name_lower and "microphone" in name_lower:
                score += 20

            if score > 0:
                candidates.append((i, name, score))

        if not candidates:
            return None, ""

        candidates.sort(key=lambda t: (-t[2], t[1].lower()))
        idx, name, _ = candidates[0]
        return idx, name

    def start_recording_overwrite(self, output_path: Path) -> None:
        """
        Start microphone recording and overwrite output_path when finished.

        Notes:
        - Always tries to use the Mac *built-in* microphone (not Bluetooth headphones).
        - On macOS, a headset mic can switch audio into low-quality "call mode".
        - If no built-in mic is found, recording does not start (see error message).
        """
        # Stop any previous recording first.
        self.stop_recording_if_active()

        try:
            import numpy as np  # type: ignore
            import sounddevice as sd  # type: ignore
        except ModuleNotFoundError:
            messagebox.showerror(
                "Missing dependency",
                "Recording needs extra libraries.\n\n"
                "Install with:\n"
                "  pip install -r requirements.txt\n",
            )
            return

        try:
            output_path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            messagebox.showerror("File error", f"Could not create recordings folder:\n{e}")
            return

        device_index, device_name = self._select_builtin_microphone_index()
        if device_index is None:
            device_lines = self._list_input_devices_for_debug()
            listing = "\n".join(device_lines) if device_lines else "  (could not list devices)"
            messagebox.showerror(
                "Built-in microphone not found",
                "This study records from your Mac's built-in microphone only "
                "(not Bluetooth headphones or external headsets).\n\n"
                "No built-in mic was detected. Input devices sounddevice sees:\n"
                f"{listing}\n\n"
                "In System Settings → Sound → Input, pick your Mac's microphone, "
                "or disconnect Bluetooth headphones and try again.",
            )
            return

        self._rec_device_name = device_name
        print(f"[Recording] Using built-in mic: {device_name!r} (device index {device_index})")

        self._rec_frames = []
        self._rec_output_path = output_path

        def callback(indata, frames, time_info, status) -> None:  # noqa: ANN001
            if status:
                pass
            self._rec_frames.append(indata.copy())

        try:
            self._rec_stream = sd.InputStream(
                samplerate=self._rec_samplerate,
                channels=self._rec_channels,
                callback=callback,
                dtype="float32",
                device=device_index,
            )
            self._rec_stream.start()
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(
                "Recording error",
                "Could not start microphone recording.\n\n"
                f"Selected device: {device_name}\n\n"
                "On macOS you may need to allow microphone access for Python/Cursor "
                "in System Settings → Privacy & Security → Microphone.\n\n"
                f"{e}",
            )
            self._rec_stream = None
            self._rec_frames = []
            self._rec_output_path = None

    def stop_recording_if_active(self) -> None:
        """Stop the mic recording stream and write a WAV file."""
        if not hasattr(self, "_rec_stream") or self._rec_stream is None:
            return

        try:
            import numpy as np  # type: ignore
            import soundfile as sf  # type: ignore
        except ModuleNotFoundError:
            # If dependencies vanished, just stop stream.
            try:
                self._rec_stream.stop()
                self._rec_stream.close()
            except Exception:
                pass
            self._rec_stream = None
            self._rec_frames = []
            self._rec_output_path = None
            return

        stream = self._rec_stream
        self._rec_stream = None

        try:
            stream.stop()
            stream.close()
        except Exception:
            pass

        if not self._rec_output_path:
            self._rec_frames = []
            return

        try:
            if self._rec_frames:
                audio = np.concatenate(self._rec_frames, axis=0)
            else:
                audio = np.zeros((0, self._rec_channels), dtype="float32")

            # Save as WAV (simple and reliable). MP3 encoding needs extra tools.
            sf.write(str(self._rec_output_path), audio, self._rec_samplerate, subtype="PCM_16")
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("Recording error", f"Could not save recording:\n{e}")
        finally:
            self._rec_frames = []
            self._rec_output_path = None

    # -----------------------------
    # Optional preload helper (responsiveness)
    # -----------------------------
    def preload_music_if_possible(self, file_path: Path | None) -> None:
        """
        Preload an audio file so Play feels instant.

        This is called when a trial/stage loads (not on the Play click), so any mp3-load delay
        happens while the participant is reading the screen rather than when they click.
        """
        if file_path is None or (not file_path.exists()):
            return
        if self._loaded_music_path == file_path and self._mixer_ready and self._pygame is not None:
            return

        def do_load() -> None:
            try:
                self._pygame.mixer.music.load(str(file_path))
                self._loaded_music_path = file_path
            except Exception:
                # Silent failure for preload; Play will still attempt load and show errors if needed.
                pass

        self._when_mixer_ready(do_load)

    def start_timeline_playback(
        self,
        file_path: Path | None,
        *,
        delay_ms: int,
        on_timeline_init: callable,
        on_timeline_tick: callable,
        on_timeline_done: callable,
        on_audio_start: Callable[[], None] | None = None,
    ) -> None:
        """
        Start "study-style" playback with a visible timeline:
        - 2-second delay BEFORE audio starts
        - then actual audio playback

        Responsiveness / lag (what we fixed here):
        - Doing pygame import, mixer.init(), and music.load() *directly inside the button
          command* can block the main thread for a bit — the window would not repaint and
          clicks can feel "delayed". We return quickly and use after(1, ...) to start the
          heavy work on the next event-loop tick so Tk can process UI first.
        - The progress loop already uses after() (never time.sleep); we lowered the tick rate
          slightly (_TIMELINE_TICK_MS) because updating a widget 30+ times per second is more
          work than participants need for a simple bar.
        """
        if file_path is None:
            messagebox.showinfo("No audio file", "No audio file is available for this trial.")
            return

        if not file_path.exists():
            messagebox.showerror("File not found", f"Could not find:\n{file_path}")
            return

        # Stop any old playback. This also bumps _timeline_gen so an older deferred "Play"
        # cannot start a second timeline by mistake.
        self.stop_timeline_playback()
        play_id = self._timeline_gen

        def deferred_start() -> None:
            # User may have started a newer trial / newer Play; ignore stale work.
            if self._timeline_gen != play_id:
                return
            self._timeline_defer_after = None
            self._when_mixer_ready(
                lambda: self._run_timeline_setup_and_ticks(
                    file_path,
                    delay_ms=delay_ms,
                    play_id=play_id,
                    on_timeline_init=on_timeline_init,
                    on_timeline_tick=on_timeline_tick,
                    on_timeline_done=on_timeline_done,
                    on_audio_start=on_audio_start,
                )
            )

        # Let Tkinter handle one UI pass (button state, repaint) before audio I/O.
        self._timeline_defer_after = self.after(1, deferred_start)

    def _run_timeline_setup_and_ticks(
        self,
        file_path: Path,
        *,
        delay_ms: int,
        play_id: int,
        on_timeline_init: callable,
        on_timeline_tick: callable,
        on_timeline_done: callable,
        on_audio_start: Callable[[], None] | None,
    ) -> None:
        """
        Prepare audio + start ticking.

        Responsiveness goal:
        - mp3 loading can block and cause the macOS rainbow spinner.
        - We load/prepare audio in a background thread (no Tk calls there),
          then start the 2-second delay + timeline once ready.
        """
        if self._timeline_gen != play_id:
            return

        # Prepare audio on the Tk thread for stability.
        # To keep clicks responsive, we recommend preloading the next file when the page loads/stage changes.
        if not self._ensure_pygame_and_mixer_ready():
            return

        try:
            self._pygame.mixer.music.stop()
            # If the file was preloaded, avoid re-loading on the Play click.
            # MP3 load can block the Tk thread and cause the macOS rainbow spinner.
            if self._loaded_music_path != file_path:
                self._pygame.mixer.music.load(str(file_path))
                self._loaded_music_path = file_path
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("Audio error", f"Could not load audio:\n{e}")
            return

        audio_seconds = self.get_audio_duration_seconds(file_path)
        audio_ms = max(0, int(float(audio_seconds) * 1000))
        total_ms = delay_ms + audio_ms

        on_timeline_init(total_ms, delay_ms)

        start_time = time.perf_counter()
        audio_started = {"value": False}
        self._timeline_running = True

        def tick() -> None:
            if not self._timeline_running or self._timeline_gen != play_id:
                return

            elapsed_ms = int((time.perf_counter() - start_time) * 1000)
            if elapsed_ms < 0:
                elapsed_ms = 0

            on_timeline_tick(min(elapsed_ms, total_ms))

            if (not audio_started["value"]) and elapsed_ms >= delay_ms:
                audio_started["value"] = True
                try:
                    self._pygame.mixer.music.play()
                except Exception:
                    pass

                if on_audio_start is not None:
                    try:
                        on_audio_start()
                    except Exception:
                        pass

            if audio_started["value"]:
                try:
                    if not self._pygame.mixer.music.get_busy():
                        self._timeline_running = False
                        on_timeline_done()
                        return
                except Exception:
                    pass

            if elapsed_ms >= total_ms:
                self._timeline_running = False
                on_timeline_done()
                return

            self._timeline_tick_after = self.after(_TIMELINE_TICK_MS, tick)

        tick()


class BioPage(ttk.Frame):
    def __init__(self, parent: ttk.Frame, controller: App):
        super().__init__(parent)
        self.controller = controller

        content = ttk.Frame(self, padding=28)
        content.pack(expand=True)

        ttk.Label(content, text="Participant Information", style="Title.TLabel").pack(
            pady=(0, 16)
        )
        ttk.Label(
            content,
            text="Session label — used to organize saved recordings for this run",
            style="Muted.TLabel",
            justify="center",
        ).pack(pady=(0, 8))

        entry_frame = ttk.Frame(content)
        entry_frame.pack(pady=(0, 6))
        ttk.Entry(
            entry_frame,
            textvariable=controller.session_label_var,
            width=42,
        ).pack()
        ttk.Label(
            content,
            text="Examples: drum_session, no_drum_6_10, participant_01",
            style="Muted.TLabel",
            justify="center",
        ).pack(pady=(0, 12))

        ttk.Label(
            content,
            text="Study day",
            style="Muted.TLabel",
            justify="center",
        ).pack(pady=(0, 4))
        day_frame = ttk.Frame(content)
        day_frame.pack(pady=(0, 6))
        self.day_combo = ttk.Combobox(
            day_frame,
            textvariable=controller.study_day_var,
            values=("Day 1", "Day 2"),
            state="readonly",
            width=12,
        )
        self.day_combo.pack()
        ttk.Label(
            content,
            text="Day 1 = all rhythm alone + 7 of 12/8   ·   Day 2 = 7 of 3/4",
            style="Muted.TLabel",
            justify="center",
        ).pack(pady=(0, 24))

        ttk.Button(
            content,
            text="Next →",
            command=self._on_next,
            style="Primary.TButton",
        ).pack()

    def _on_next(self) -> None:
        # Always rebuild for the day currently selected, even if you already
        # started the other day. Then create (or keep) that day's session folder.
        self.controller.apply_study_day()
        self.controller.finalize_session_storage()
        self.controller.show_frame(TitlePage)


class TitlePage(ttk.Frame):
    def __init__(self, parent: ttk.Frame, controller: App):
        super().__init__(parent)

        # This page fits between BioPage and InstructionsPage.
        # It acts as a clean title/intro screen for the study.
        page = ttk.Frame(self, padding=18)
        page.pack(expand=True, fill="both")

        # Center the title both horizontally and vertically.
        title_area = ttk.Frame(page)
        title_area.pack(expand=True)

        self._hero_label = ttk.Label(
            title_area,
            text="Measuring Rhythmic Complexity in the West African Standard Pattern",
            style="Hero.TLabel",
            wraplength=900,
            justify="center",
        )
        self._hero_label.pack()
        self.controller = controller

        # Large, easy-to-click button at the bottom.
        ttk.Button(
            page,
            text="Continue",
            command=lambda: controller.show_frame(InstructionsPage),
            style="Primary.TButton",
        ).pack(pady=(10, 6))

    def on_ui_scale_changed(self) -> None:
        """Update wrap length when the window grows so the title stays balanced."""
        w = max(600, self.controller.winfo_width())
        self._hero_label.configure(wraplength=max(520, int(w * 0.82)))


class InstructionsPage(ttk.Frame):
    def __init__(self, parent: ttk.Frame, controller: App):
        super().__init__(parent)

        self.controller = controller
        # Keep references so we can widen wraplength on fullscreen resize.
        self._wrap_labels: list[ttk.Label] = []

        # Centered block: common in lab tasks so participants can scan quickly.
        page = ttk.Frame(self, padding=18)
        page.pack(expand=True, fill="both")

        center = ttk.Frame(page)
        center.pack(expand=True, fill="both")

        body = ttk.Frame(center)
        body.pack(anchor="n", fill="x")

        # For Phase 1 formatting: keep every line aligned to the same left edge.
        # We center the *block*, but left-align the *text* for clean, consistent scanning.
        def add_line(text: str, style: str, pady_below: tuple[int, int]) -> None:
            lb = ttk.Label(body, text=text, style=style, justify="left")
            self._wrap_labels.append(lb)
            lb.pack(anchor="w", pady=pady_below)

        add_line("Instructions", "InstructionsTitle.TLabel", (0, 28))

        add_line(
            "Please read the following instructions carefully before beginning.",
            "InstructionsBody.TLabel",
            (0, 26),
        )

        add_line(
            "1. You will listen to a series of rhythmic patterns, one by one.",
            "InstructionsBody.TLabel",
            (0, 18),
        )
        add_line(
            "2. For each trial, click the Play button to begin.",
            "InstructionsBody.TLabel",
            (0, 18),
        )
        add_line(
            "3. After you click Play, there will be a 2-second delay before the audio starts.",
            "InstructionsBody.TLabel",
            (0, 18),
        )
        add_line(
            "4. Listen carefully to each pattern.",
            "InstructionsBody.TLabel",
            (0, 18),
        )
        add_line(
            "5. After listening, rate the rhythmic complexity on a scale from 1 to 5, "
            "where 1 is very simple / easy and 5 is most complex / difficult.",
            "InstructionsBody.TLabel",
            (0, 18),
        )
        add_line(
            "6. After selecting your rating, click Next to continue.",
            "InstructionsBody.TLabel",
            (0, 28),
        )

        add_line(
            "When you are ready, click Begin.",
            "InstructionsFinal.TLabel",
            (0, 34),
        )

        nav = ttk.Frame(page)
        nav.pack(side="bottom", pady=(16, 8))

        ttk.Button(
            nav,
            text="← Back",
            command=lambda: controller.show_frame(TitlePage),
            style="InstructionNavBack.TButton",
        ).grid(row=0, column=0, padx=18)
        ttk.Button(
            nav,
            text="Begin",
            command=controller.start_study,
            style="InstructionNavBegin.TButton",
        ).grid(row=0, column=1, padx=18)

        nav.grid_columnconfigure(0, weight=1)
        nav.grid_columnconfigure(1, weight=1)
        nav.grid_anchor("center")

    def on_ui_scale_changed(self) -> None:
        """Widen instruction lines on large windows / fullscreen."""
        wrap = self.controller.instruction_content_wrap()
        for lb in self._wrap_labels:
            lb.configure(wraplength=wrap)

    def on_page_shown(self) -> None:
        self.on_ui_scale_changed()


class TransitionPage(ttk.Frame):
    def __init__(self, parent: ttk.Frame, controller: App):
        super().__init__(parent)

        self.controller = controller
        self.title_var = tk.StringVar(value="")

        content = ttk.Frame(self, padding=18)
        content.pack(expand=True)

        ttk.Label(content, textvariable=self.title_var, style="Title.TLabel").pack(
            pady=(0, 14)
        )
        ttk.Label(content, text="Press Next when you're ready.", style="Muted.TLabel").pack(
            pady=(0, 24)
        )

        ttk.Button(
            content, text="Next →", command=self.controller.on_transition_next, style="Primary.TButton"
        ).pack()

    def set_message(self, title: str) -> None:
        self.title_var.set(title)


class Phase2TitlePage(ttk.Frame):
    def __init__(self, parent: ttk.Frame, controller: App):
        super().__init__(parent)
        self.controller = controller

        # Phase 2 entry screen (appears after Phase 1 ends).
        page = ttk.Frame(self, padding=18)
        page.pack(expand=True, fill="both")

        center = ttk.Frame(page)
        center.pack(expand=True)

        ttk.Label(center, text="Phase 2: Metric Complexity", style="Hero.TLabel").pack(pady=(0, 22))

        ttk.Button(
            page,
            text="Continue",
            command=lambda: controller.show_frame(Phase2InstructionsPage),
            style="Primary.TButton",
        ).pack(pady=(10, 6))

    def on_page_shown(self) -> None:
        # Pay pygame import + mixer init while the participant reads (not on first Play click).
        self.controller.warm_audio_engine()


class Phase2InstructionsPage(ttk.Frame):
    def __init__(self, parent: ttk.Frame, controller: App):
        super().__init__(parent)

        self.controller = controller
        # Mixed tk.Label / ttk.Label widgets whose wraplength updates on resize.
        self._wrap_labels: list = []
        self._example_icon_labels: list[tk.Label] = []
        self._example_text_labels: list[tk.Label] = []

        page = ttk.Frame(self, padding=(20, 4, 20, 4))
        page.pack(expand=True, fill="both")

        nav = ttk.Frame(page)
        nav.pack(side="bottom", pady=(8, 6))

        ttk.Button(
            nav,
            text="← Back",
            command=lambda: controller.show_frame(Phase2TitlePage),
            style="InstructionNavBack.TButton",
        ).grid(row=0, column=0, padx=8)

        ttk.Button(
            nav,
            text="Begin",
            command=controller.start_phase2,
            style="InstructionNavBegin.TButton",
        ).grid(row=0, column=1, padx=8)

        nav.grid_columnconfigure(0, weight=1)
        nav.grid_columnconfigure(1, weight=1)
        nav.grid_anchor("center")

        center = ttk.Frame(page)
        center.pack(fill="both", expand=True, padx=16)

        body = ttk.Frame(center)
        body.pack(anchor="n", fill="x", pady=(0, 4))

        ttk.Label(body, text="Phase 2: Metric Complexity", style="InstructionsTitle.TLabel").pack(
            anchor="center", pady=(0, 6)
        )

        def add_line(parent: ttk.Frame, text: str, style: str, pady_below: tuple[int, int]) -> None:
            lb = ttk.Label(parent, text=text, style=style, justify="left")
            self._wrap_labels.append(lb)
            lb.pack(anchor="w", pady=pady_below)

        add_line(
            body,
            "Please read the following instructions carefully before beginning",
            "InstructionsBody.TLabel",
            (0, 6),
        )

        numbered_indent = controller.instruction_body_indent_px()
        self._numbered_instructions = ttk.Frame(body)
        self._numbered_instructions.pack(anchor="w", fill="x", padx=(numbered_indent, 0))
        numbered = self._numbered_instructions

        examples = controller.phase2_instruction_examples
        beat_rhythm_path = examples.get("beat_rhythm") or controller._default_instruction_exposure()
        beat_path = examples.get("beat")
        rhythm_path = examples.get("rhythm")

        add_line(
            numbered,
            "1. In this phase, you will hear several musical patterns. "
            "Each musical pattern will be repeated across 4 trials",
            "InstructionsBody.TLabel",
            (0, 5),
        )
        add_line(
            numbered,
            "2. For each trial, you will first hear one rhythm played together with an underlying beat",
            "InstructionsBody.TLabel",
            (0, 3),
        )

        add_instruction_audio_examples(
            numbered,
            controller,
            self._wrap_labels,
            self._example_icon_labels,
            self._example_text_labels,
            section_label="Audio examples:",
            rows=[
                (beat_rhythm_path, "Beat + rhythm - what you will hear first"),
                (rhythm_path, "Rhythm - a rhythm that plays on top of the beat"),
                (
                    beat_path,
                    "Beat - a steady pulse that you will try to reproduce while listening to the rhythm",
                ),
            ],
        )

        add_line(
            numbered,
            "3. Listen carefully to how the rhythm lines up with the beat",
            "InstructionsBody.TLabel",
            (0, 5),
        )
        add_line(
            numbered,
            "4. After this, you will hear the same rhythm again without the beat",
            "InstructionsBody.TLabel",
            (0, 5),
        )
        add_line(
            numbered,
            "5. Your task is to reproduce the beat you heard previously while listening to the rhythm",
            "InstructionsBody.TLabel",
            (0, 4),
        )
        add_line(
            numbered,
            "Green means listen only. Red means your response is being recorded automatically",
            "InstructionsBody.TLabel",
            (6, 4),
        )
        begin_note = ttk.Label(
            body,
            text="Click Begin when you are ready to start",
            style="InstructionsFinal.TLabel",
            justify="center",
        )
        begin_note.pack(anchor="center", pady=(4, 6))
        self._wrap_labels.append(begin_note)

    def on_page_shown(self) -> None:
        c = self.controller
        self.on_ui_scale_changed()
        c.warm_audio_engine()
        # First Phase 2 trial step is always exposure (12/8 with beat).
        c.preload_music_if_possible(c._default_instruction_exposure())

    def on_ui_scale_changed(self) -> None:
        wrap = self.controller.instruction_content_wrap()
        for lb in self._wrap_labels:
            lb.configure(wraplength=wrap)
        inset = self.controller.instruction_body_indent_px()
        self._numbered_instructions.pack_configure(padx=(inset, 0))
        icon_font = self.controller.FONTS["instruction_example_icon"]
        text_font = self.controller.FONTS["instruction_example"]
        for lb in self._example_icon_labels:
            lb.configure(font=icon_font)
        for lb in self._example_text_labels:
            lb.configure(font=text_font)


class Phase2TrialPage(ttk.Frame):
    """
    Phase 2 (Metric Complexity) – one rhythm per trial, 4 repetitions each.

    Each repetition:
      1) Exposure: listen with the beat (12/8 or 3/4)
      2) Test:     rhythm alone — reproduce the beat (recorded)
    """

    def __init__(self, parent: ttk.Frame, controller: App):
        super().__init__(parent)
        self.controller = controller

        self.exposure_file: Path | None = None
        self.test_file: Path | None = None
        self.trial_state: dict = {}
        self.repeats = 4
        self.rep_index = 1  # 1-based
        self.stage = "exposure"  # "exposure" or "test"
        # Track whether the participant already used Play for the current step.
        # Requirement: each step can only be played once (prevents double-play overlap).
        self._played = {"exposure": False, "test": False}

        self._timeline_total_ms = 0
        self._timeline_delay_ms = 2000

        content = ttk.Frame(self, padding=22)
        content.pack(expand=True, fill="both")
        self._content = content

        self.counter_var = tk.StringVar(value="")
        self.header_var = tk.StringVar(value="")
        self.sub_var = tk.StringVar(value="")

        # A colored header band makes it obvious whether the participant is listening or recording.
        self.header_band = ttk.Frame(content, style="Phase2Listen.TFrame", padding=(14, 14))
        self.header_band.pack(fill="x", pady=(0, 18))

        self.counter_label = ttk.Label(
            self.header_band,
            textvariable=self.counter_var,
            style="Phase2Listen.Subtitle.TLabel",
        )
        self.counter_label.pack(anchor="w", pady=(0, 8))
        self.header_label = ttk.Label(
            self.header_band,
            textvariable=self.header_var,
            style="Phase2Listen.Title.TLabel",
            justify="left",
            wraplength=900,
        )
        self.header_label.pack(anchor="w", pady=(0, 8))
        self.sub_label = ttk.Label(
            self.header_band,
            textvariable=self.sub_var,
            style="Phase2Listen.Subtitle.TLabel",
            justify="left",
            wraplength=900,
        )
        self.sub_label.pack(anchor="w")

        _timeline, self.marker_canvas, self.progress_bar = setup_playback_timeline(
            content, self.controller
        )
        self._marker_canvas_height = self.controller.timeline_marker_canvas_height()
        self.marker_canvas.bind("<Configure>", lambda _e: self.draw_audio_start_marker())

        self.play_btn = ttk.Button(content, text="Play", command=self.on_play, style="Primary.TButton")
        self.play_btn.pack(pady=(0, 18))

        # This button "pops up" (enables) to move to the next step.
        self.next_step_btn = ttk.Button(
            content,
            text="Continue →",
            command=self.on_continue,
            style="Primary.TButton",
            state="disabled",
        )
        self.next_step_btn.pack(pady=(0, 6))

        self._refresh_text()

    def start_trial(
        self,
        *,
        exposure_file: Path | None,
        test_file: Path | None,
        repeats: int = 4,
        trial_state: dict | None = None,
    ) -> None:
        """Initialize the page for one Phase 2 rhythm (always starts at rep 1/4)."""
        self.exposure_file = exposure_file
        self.test_file = test_file
        self.trial_state = trial_state or {}
        self.repeats = repeats
        self.rep_index = 1
        self.stage = "exposure"
        self._played = {"exposure": False, "test": False}
        self.controller.stop_timeline_playback()
        self.progress_bar.configure(value=0)
        self._timeline_total_ms = 0
        self.draw_audio_start_marker()
        self.next_step_btn.configure(state="disabled")
        self.play_btn.configure(state="normal")
        self._refresh_text()
        # Preload as soon as Tk is idle (before Play): faster than after(10,...).
        self.after_idle(lambda: self.controller.preload_music_if_possible(self.exposure_file))

    def on_page_shown(self) -> None:
        self.controller.preload_music_if_possible(self._current_file())

    def _test_audio_ready(self) -> bool:
        return self.test_file is not None and self.test_file.exists()

    def _refresh_text(self) -> None:
        block = self.trial_state.get("block_label", "")
        rid = self.trial_state.get("rhythm_id", "")
        overall = self.trial_state.get("overall_trial_num")
        total = self.trial_state.get("total_trials")
        if block and rid:
            parts = [f"{block} · {rid} · {self.rep_index}/{self.repeats}"]
            if overall and total:
                parts.append(f"(rhythm {overall}/{total})")
            self.counter_var.set("  ".join(parts))
        else:
            self.counter_var.set(f"{self.rep_index}/{self.repeats}")

        if self.stage == "exposure":
            self.header_var.set("Listen to the rhythm with the beat")
            self.sub_var.set("When audio ends, click Continue")
            self.header_band.configure(style="Phase2Listen.TFrame")
            self.counter_label.configure(style="Phase2Listen.Subtitle.TLabel")
            self.header_label.configure(style="Phase2Listen.Title.TLabel")
            self.sub_label.configure(style="Phase2Listen.Subtitle.TLabel")
            return

        self.header_var.set("Reproduce the beat while listening to the rhythm")
        if self._test_audio_ready():
            self.sub_var.set("What you play will be recorded automatically")
        else:
            self.sub_var.set(
                "Rhythm-alone audio not uploaded yet — no playback or recording. "
                "Click Continue when ready."
            )
        self.header_band.configure(style="Phase2Record.TFrame")
        self.counter_label.configure(style="Phase2Record.Subtitle.TLabel")
        self.header_label.configure(style="Phase2Record.Title.TLabel")
        self.sub_label.configure(style="Phase2Record.Subtitle.TLabel")

    def _current_file(self) -> Path | None:
        return self.exposure_file if self.stage == "exposure" else self.test_file

    def on_play(self) -> None:
        """Play the current stage (exposure/test) with the same 2s delay + timeline behavior."""
        self.next_step_btn.configure(state="disabled")
        if self._played.get(self.stage, False):
            return
        if self.stage == "test" and not self._test_audio_ready():
            return
        self._played[self.stage] = True
        self.play_btn.configure(state="disabled")

        def on_audio_start() -> None:
            if self.stage != "test" or not self._test_audio_ready():
                return
            out_path = self.controller.phase2_recording_path(
                self.trial_state, self.rep_index, self.repeats
            )
            self.after(1, lambda: self.controller.start_recording_overwrite(out_path))

        def on_init(total_ms: int, delay_ms: int) -> None:
            self._timeline_total_ms = max(1, total_ms)
            self._timeline_delay_ms = delay_ms
            self.progress_bar.configure(maximum=self._timeline_total_ms)
            self.progress_bar.configure(value=0)
            self.draw_audio_start_marker()

        def on_tick(elapsed_ms: int) -> None:
            self.progress_bar.configure(value=elapsed_ms)

        def on_done() -> None:
            self.progress_bar.configure(value=self._timeline_total_ms)
            # Stop recording when playback ends (test step only).
            if self.stage == "test":
                self.controller.stop_recording_if_active()
            # "Pop up" the Continue button after playback is done.
            self.next_step_btn.configure(state="normal")

        self.controller.start_timeline_playback(
            self._current_file(),
            delay_ms=2000,
            on_timeline_init=on_init,
            on_timeline_tick=on_tick,
            on_timeline_done=on_done,
            on_audio_start=on_audio_start,
        )

    def on_continue(self) -> None:
        """Advance Exposure → Test, then Test → next repetition (until 4/4)."""
        self.controller.stop_timeline_playback()
        self.progress_bar.configure(value=0)
        self.next_step_btn.configure(state="disabled")

        if self.stage == "exposure":
            self.stage = "test"
            self._refresh_text()
            if self._test_audio_ready():
                self.play_btn.configure(state=("disabled" if self._played["test"] else "normal"))
                self.next_step_btn.configure(state="disabled")
                self.after_idle(lambda: self.controller.preload_music_if_possible(self.test_file))
            else:
                self.play_btn.configure(state="disabled")
                self.next_step_btn.configure(state="normal")
            return

        # Finished test: move to next repetition.
        if self.rep_index < self.repeats:
            self.rep_index += 1
            self.stage = "exposure"
            self._played = {"exposure": False, "test": False}
            self.play_btn.configure(state="normal")
            self._refresh_text()
            # Preload next exposure file (same file in this demo).
            self.after_idle(lambda: self.controller.preload_music_if_possible(self.exposure_file))
            return

        # Finished 4/4 for this rhythm → next rhythm or Phase 3.
        self.controller.finish_phase2_trial()

    def draw_audio_start_marker(self) -> None:
        self.marker_canvas.delete("all")
        width = self.marker_canvas.winfo_width()
        height = self.marker_canvas.winfo_height()
        if width <= 2 or self._timeline_total_ms <= 0:
            return

        x = int((self._timeline_delay_ms / float(self._timeline_total_ms)) * width)
        x = max(2, min(width - 2, x))

        line_w = max(2, int(round(3 * self.controller._ui_scale)))
        self.marker_canvas.create_line(x, 2, x, height - 2, fill="#111827", width=line_w)
        self.marker_canvas.create_text(
            x + 8,
            height // 2,
            text="Audio starts here",
            anchor="w",
            fill=self.controller.COLORS["text"],
            font=self.controller.FONTS["small"],
        )

    def on_ui_scale_changed(self) -> None:
        h = self.controller.timeline_marker_canvas_height()
        self._marker_canvas_height = h
        self.marker_canvas.configure(height=h)
        pad = max(18, int(round(22 * self.controller._ui_scale)))
        self._content.configure(padding=pad)
        w = max(600, self.controller.winfo_width())
        self.header_label.configure(wraplength=max(520, int(w * 0.82)))
        self.sub_label.configure(wraplength=max(520, int(w * 0.82)))
        self.draw_audio_start_marker()
        refresh_bar = getattr(self.progress_bar, "refresh_scale", None)
        if refresh_bar:
            refresh_bar()


# -----------------------------
# Phase 3: Performance Complexity
# -----------------------------
# Phase 3 mirrors Phase 2's structure on purpose so the code stays familiar:
#   - same colors (blue listen / red record)
#   - same Play + Continue + 2s preroll + timeline
#   - same automatic recording behavior
# The task differs:
#   - Phase 2 reproduce-the-BEAT while hearing the RHYTHM alone (audio/rhythm_alone)
#   - Phase 3 reproduce-the-RHYTHM while hearing the BEAT alone (audio/beat_alone)


class Phase3TitlePage(ttk.Frame):
    def __init__(self, parent: ttk.Frame, controller: App):
        super().__init__(parent)
        self.controller = controller

        page = ttk.Frame(self, padding=18)
        page.pack(expand=True, fill="both")

        center = ttk.Frame(page)
        center.pack(expand=True)

        ttk.Label(
            center,
            text="Phase 3: Performance Complexity",
            style="Hero.TLabel",
        ).pack(pady=(0, 22))

        ttk.Button(
            page,
            text="Continue",
            command=lambda: controller.show_frame(Phase3InstructionsPage),
            style="Primary.TButton",
        ).pack(pady=(10, 6))

    def on_page_shown(self) -> None:
        # Warm pygame now so the first Play in Phase 3 feels instant.
        self.controller.warm_audio_engine()


class Phase3InstructionsPage(ttk.Frame):
    def __init__(self, parent: ttk.Frame, controller: App):
        super().__init__(parent)

        self.controller = controller
        self._wrap_labels: list = []
        self._example_icon_labels: list[tk.Label] = []
        self._example_text_labels: list[tk.Label] = []

        page = ttk.Frame(self, padding=(20, 4, 20, 4))
        page.pack(expand=True, fill="both")

        nav = ttk.Frame(page)
        nav.pack(side="bottom", pady=(8, 6))

        ttk.Button(
            nav,
            text="← Back",
            command=lambda: controller.show_frame(Phase3TitlePage),
            style="InstructionNavBack.TButton",
        ).grid(row=0, column=0, padx=8)

        ttk.Button(
            nav,
            text="Begin",
            command=controller.start_phase3,
            style="InstructionNavBegin.TButton",
        ).grid(row=0, column=1, padx=8)

        nav.grid_columnconfigure(0, weight=1)
        nav.grid_columnconfigure(1, weight=1)
        nav.grid_anchor("center")

        center = ttk.Frame(page)
        center.pack(fill="both", expand=True, padx=16)

        body = ttk.Frame(center)
        body.pack(anchor="n", fill="x", pady=(0, 4))

        ttk.Label(
            body, text="Phase 3: Performance Complexity", style="InstructionsTitle.TLabel"
        ).pack(anchor="center", pady=(0, 6))

        def add_line(parent: ttk.Frame, text: str, style: str, pady_below: tuple[int, int]) -> None:
            lb = ttk.Label(parent, text=text, style=style, justify="left")
            self._wrap_labels.append(lb)
            lb.pack(anchor="w", pady=pady_below)

        add_line(
            body,
            "Please read the following instructions carefully before beginning",
            "InstructionsBody.TLabel",
            (0, 6),
        )

        numbered_indent = controller.instruction_body_indent_px()
        self._numbered_instructions = ttk.Frame(body)
        self._numbered_instructions.pack(anchor="w", fill="x", padx=(numbered_indent, 0))
        numbered = self._numbered_instructions

        # Same example clips as Phase 2 (reused on purpose).
        examples = controller.phase2_instruction_examples
        beat_rhythm_path = examples.get("beat_rhythm") or controller._default_instruction_exposure()
        beat_path = examples.get("beat")
        rhythm_path = examples.get("rhythm")

        add_line(
            numbered,
            "1. In this phase, you will hear several musical patterns. "
            "Each musical pattern will be repeated across 4 trials",
            "InstructionsBody.TLabel",
            (0, 5),
        )
        add_line(
            numbered,
            "2. For each trial, you will first hear one rhythm played together with an underlying beat",
            "InstructionsBody.TLabel",
            (0, 3),
        )

        add_instruction_audio_examples(
            numbered,
            controller,
            self._wrap_labels,
            self._example_icon_labels,
            self._example_text_labels,
            section_label="Audio examples:",
            rows=[
                (beat_rhythm_path, "Beat + rhythm - what you will hear first"),
                (beat_path, "Beat - a steady pulse"),
                (
                    rhythm_path,
                    "Rhythm - a rhythm that you will try to reproduce while listening to the beat",
                ),
            ],
        )

        add_line(
            numbered,
            "3. Listen carefully to how the rhythm lines up with the beat",
            "InstructionsBody.TLabel",
            (0, 5),
        )
        add_line(
            numbered,
            "4. After this, you will hear the same beat again without the rhythm",
            "InstructionsBody.TLabel",
            (0, 5),
        )
        add_line(
            numbered,
            "5. Your task is to reproduce the rhythm you heard previously while listening to the beat",
            "InstructionsBody.TLabel",
            (0, 4),
        )
        add_line(
            numbered,
            "Green means listen only. Red means your response is being recorded automatically",
            "InstructionsBody.TLabel",
            (6, 4),
        )
        begin_note = ttk.Label(
            body,
            text="Click Begin when you are ready to start",
            style="InstructionsFinal.TLabel",
            justify="center",
        )
        begin_note.pack(anchor="center", pady=(4, 6))
        self._wrap_labels.append(begin_note)

    def on_page_shown(self) -> None:
        c = self.controller
        self.on_ui_scale_changed()
        c.warm_audio_engine()
        # First Phase 3 trial step is the same listening clip used in Phase 2 (12/8 with beat).
        c.preload_music_if_possible(c._default_instruction_exposure())

    def on_ui_scale_changed(self) -> None:
        wrap = self.controller.instruction_content_wrap()
        for lb in self._wrap_labels:
            lb.configure(wraplength=wrap)
        inset = self.controller.instruction_body_indent_px()
        self._numbered_instructions.pack_configure(padx=(inset, 0))
        icon_font = self.controller.FONTS["instruction_example_icon"]
        text_font = self.controller.FONTS["instruction_example"]
        for lb in self._example_icon_labels:
            lb.configure(font=icon_font)
        for lb in self._example_text_labels:
            lb.configure(font=text_font)


class Phase3TrialPage(ttk.Frame):
    """
    Phase 3 (Performance Complexity) – mirrors Phase 2's trial page.

    Each of the 4 repetitions runs two stages:
      1) Exposure: listen to rhythm + beat together  (blue / Phase2Listen styles)
      2) Test:     listen to the beat alone and reproduce the rhythm (red / Phase2Record styles)
    """

    def __init__(self, parent: ttk.Frame, controller: App):
        super().__init__(parent)
        self.controller = controller

        self.exposure_file: Path | None = None
        self.test_file: Path | None = None
        self.trial_state: dict = {}
        self.repeats = 4
        self.rep_index = 1
        self.stage = "exposure"
        self._played = {"exposure": False, "test": False}

        self._timeline_total_ms = 0
        self._timeline_delay_ms = 2000

        content = ttk.Frame(self, padding=22)
        content.pack(expand=True, fill="both")
        self._content = content

        self.counter_var = tk.StringVar(value="")
        self.header_var = tk.StringVar(value="")
        self.sub_var = tk.StringVar(value="")

        self.header_band = ttk.Frame(content, style="Phase2Listen.TFrame", padding=(14, 14))
        self.header_band.pack(fill="x", pady=(0, 18))

        self.counter_label = ttk.Label(
            self.header_band,
            textvariable=self.counter_var,
            style="Phase2Listen.Subtitle.TLabel",
        )
        self.counter_label.pack(anchor="w", pady=(0, 8))

        self.header_label = ttk.Label(
            self.header_band,
            textvariable=self.header_var,
            style="Phase2Listen.Title.TLabel",
            justify="left",
            wraplength=900,
        )
        self.header_label.pack(anchor="w", pady=(0, 8))

        self.sub_label = ttk.Label(
            self.header_band,
            textvariable=self.sub_var,
            style="Phase2Listen.Subtitle.TLabel",
            justify="left",
            wraplength=900,
        )
        self.sub_label.pack(anchor="w")

        _timeline, self.marker_canvas, self.progress_bar = setup_playback_timeline(
            content, self.controller
        )
        self._marker_canvas_height = self.controller.timeline_marker_canvas_height()
        self.marker_canvas.bind("<Configure>", lambda _e: self.draw_audio_start_marker())

        self.play_btn = ttk.Button(content, text="Play", command=self.on_play, style="Primary.TButton")
        self.play_btn.pack(pady=(0, 18))

        self.next_step_btn = ttk.Button(
            content,
            text="Continue →",
            command=self.on_continue,
            style="Primary.TButton",
            state="disabled",
        )
        self.next_step_btn.pack(pady=(0, 6))

        self._refresh_text()

    def start_trial(
        self,
        *,
        exposure_file: Path | None,
        test_file: Path | None,
        repeats: int = 4,
        trial_state: dict | None = None,
    ) -> None:
        self.exposure_file = exposure_file
        self.test_file = test_file
        self.trial_state = trial_state or {}
        self.repeats = repeats
        self.rep_index = 1
        self.stage = "exposure"
        self._played = {"exposure": False, "test": False}
        self.controller.stop_timeline_playback()
        self.progress_bar.configure(value=0)
        self._timeline_total_ms = 0
        self.draw_audio_start_marker()
        self.next_step_btn.configure(state="disabled")
        self.play_btn.configure(state="normal")
        self._refresh_text()
        self.after_idle(lambda: self.controller.preload_music_if_possible(self.exposure_file))

    def on_page_shown(self) -> None:
        self.controller.preload_music_if_possible(self._current_file())

    def _refresh_text(self) -> None:
        block = self.trial_state.get("block_label", "")
        rid = self.trial_state.get("rhythm_id", "")
        overall = self.trial_state.get("overall_trial_num")
        total = self.trial_state.get("total_trials")
        if block and rid:
            parts = [f"{block} · {rid} · {self.rep_index}/{self.repeats}"]
            if overall and total:
                parts.append(f"(rhythm {overall}/{total})")
            self.counter_var.set("  ".join(parts))
        else:
            self.counter_var.set(f"{self.rep_index}/{self.repeats}")

        if self.stage == "exposure":
            self.header_var.set("Listen to the rhythm with the beat")
            self.sub_var.set("When audio ends, click Continue")
            self.header_band.configure(style="Phase2Listen.TFrame")
            self.counter_label.configure(style="Phase2Listen.Subtitle.TLabel")
            self.header_label.configure(style="Phase2Listen.Title.TLabel")
            self.sub_label.configure(style="Phase2Listen.Subtitle.TLabel")
            return

        self.header_var.set("Reproduce the rhythm while listening to the beat")
        self.sub_var.set("What you play will be recorded automatically")
        self.header_band.configure(style="Phase2Record.TFrame")
        self.counter_label.configure(style="Phase2Record.Subtitle.TLabel")
        self.header_label.configure(style="Phase2Record.Title.TLabel")
        self.sub_label.configure(style="Phase2Record.Subtitle.TLabel")

    def _current_file(self) -> Path | None:
        return self.exposure_file if self.stage == "exposure" else self.test_file

    def on_play(self) -> None:
        self.next_step_btn.configure(state="disabled")
        if self._played.get(self.stage, False):
            return
        self._played[self.stage] = True
        self.play_btn.configure(state="disabled")

        def on_audio_start() -> None:
            if self.stage != "test":
                return
            out_path = self.controller.phase3_recording_path(
                self.trial_state, self.rep_index, self.repeats
            )
            self.after(1, lambda: self.controller.start_recording_overwrite(out_path))

        def on_init(total_ms: int, delay_ms: int) -> None:
            self._timeline_total_ms = max(1, total_ms)
            self._timeline_delay_ms = delay_ms
            self.progress_bar.configure(maximum=self._timeline_total_ms)
            self.progress_bar.configure(value=0)
            self.draw_audio_start_marker()

        def on_tick(elapsed_ms: int) -> None:
            self.progress_bar.configure(value=elapsed_ms)

        def on_done() -> None:
            self.progress_bar.configure(value=self._timeline_total_ms)
            if self.stage == "test":
                self.controller.stop_recording_if_active()
            self.next_step_btn.configure(state="normal")

        self.controller.start_timeline_playback(
            self._current_file(),
            delay_ms=2000,
            on_timeline_init=on_init,
            on_timeline_tick=on_tick,
            on_timeline_done=on_done,
            on_audio_start=on_audio_start,
        )

    def on_continue(self) -> None:
        self.controller.stop_timeline_playback()
        self.progress_bar.configure(value=0)
        self.next_step_btn.configure(state="disabled")

        if self.stage == "exposure":
            self.stage = "test"
            self.play_btn.configure(state=("disabled" if self._played["test"] else "normal"))
            self._refresh_text()
            self.after_idle(lambda: self.controller.preload_music_if_possible(self.test_file))
            return

        if self.rep_index < self.repeats:
            self.rep_index += 1
            self.stage = "exposure"
            self._played = {"exposure": False, "test": False}
            self.play_btn.configure(state="normal")
            self._refresh_text()
            self.after_idle(lambda: self.controller.preload_music_if_possible(self.exposure_file))
            return

        # Finished 4/4 for this rhythm → next rhythm or end.
        self.controller.finish_phase3_trial()

    def draw_audio_start_marker(self) -> None:
        self.marker_canvas.delete("all")
        width = self.marker_canvas.winfo_width()
        height = self.marker_canvas.winfo_height()
        if width <= 2 or self._timeline_total_ms <= 0:
            return

        x = int((self._timeline_delay_ms / float(self._timeline_total_ms)) * width)
        x = max(2, min(width - 2, x))

        line_w = max(2, int(round(3 * self.controller._ui_scale)))
        self.marker_canvas.create_line(x, 2, x, height - 2, fill="#111827", width=line_w)
        self.marker_canvas.create_text(
            x + 8,
            height // 2,
            text="Audio starts here",
            anchor="w",
            fill=self.controller.COLORS["text"],
            font=self.controller.FONTS["small"],
        )

    def on_ui_scale_changed(self) -> None:
        h = self.controller.timeline_marker_canvas_height()
        self._marker_canvas_height = h
        self.marker_canvas.configure(height=h)
        pad = max(18, int(round(22 * self.controller._ui_scale)))
        self._content.configure(padding=pad)
        w = max(600, self.controller.winfo_width())
        self.header_label.configure(wraplength=max(520, int(w * 0.82)))
        self.sub_label.configure(wraplength=max(520, int(w * 0.82)))
        self.draw_audio_start_marker()
        refresh_bar = getattr(self.progress_bar, "refresh_scale", None)
        if refresh_bar:
            refresh_bar()


class TrialPage(ttk.Frame):
    def __init__(self, parent: ttk.Frame, controller: App):
        super().__init__(parent)

        self.controller = controller
        self.current_file_path: Path | None = None
        self._timeline_total_ms = 0
        self._timeline_delay_ms = 2000

        # This page is reused for every trial; these fields get updated each time.
        self.block_var = tk.StringVar(value="")
        self.progress_var = tk.StringVar(value="")
        self.file_var = tk.StringVar(value="")

        content = ttk.Frame(self, padding=22)
        content.pack(expand=True, fill="both")
        self._content = content

        header = ttk.Frame(content)
        header.pack(fill="x", pady=(0, 14))

        ttk.Label(header, textvariable=self.block_var, style="Subtitle.TLabel").pack(anchor="w")
        ttk.Label(header, textvariable=self.progress_var, style="Muted.TLabel").pack(anchor="w")
        ttk.Label(header, textvariable=self.file_var, style="Muted.TLabel").pack(
            anchor="w", pady=(4, 0)
        )

        ttk.Label(
            content,
            text="Rate the rhythmic complexity",
            style="Title.TLabel",
        ).pack(pady=(0, 8))

        ttk.Label(
            content,
            text="Select a rating from 1 (simple) to 5 (complex)",
            style="Muted.TLabel",
        ).pack(pady=(0, 24))

        self.selected_rating = tk.IntVar(value=0)

        scale = ttk.Frame(content)
        scale.pack(pady=(0, 28))

        for rating in range(1, 6):
            # Use ttk.Radiobutton for a classic 1–5 horizontal scale:
            # - One option selected at a time (radiobutton behavior)
            # - Clear selected indicator (filled circle)
            # - Reliable clicking with a larger font + padding
            rb = ttk.Radiobutton(
                scale,
                text=str(rating),
                value=rating,
                variable=self.selected_rating,
                style="Scale.TRadiobutton",
            )
            rb.grid(row=0, column=rating - 1, padx=22, pady=10, sticky="nsew")

        # Make the 1–5 row centered and evenly spaced.
        for col in range(5):
            scale.grid_columnconfigure(col, weight=1)

        _timeline, self.marker_canvas, self.progress_bar = setup_playback_timeline(
            content, self.controller
        )
        self._marker_canvas_height = self.controller.timeline_marker_canvas_height()
        self.marker_canvas.bind("<Configure>", lambda _e: self.draw_audio_start_marker())

        # "Play" sits above navigation, like a typical study trial screen.
        ttk.Button(content, text="Play", command=self.on_play, style="Primary.TButton").pack(
            pady=(0, 22)
        )

        buttons = ttk.Frame(content)
        buttons.pack()

        ttk.Button(
            buttons,
            text="← Back",
            command=lambda: controller.show_frame(InstructionsPage),
            style="Secondary.TButton",
        ).grid(row=0, column=0, padx=10)

        self.next_btn = ttk.Button(buttons, text="Next →", style="Primary.TButton")
        self.next_btn.grid(row=0, column=1, padx=10)

        # Center the nav buttons and give them space.
        buttons.grid_columnconfigure(0, weight=1)
        buttons.grid_columnconfigure(1, weight=1)
        buttons.grid_anchor("center")

        def update_next_state(*_args: object) -> None:
            self.next_btn.configure(
                state=("normal" if self.selected_rating.get() != 0 else "disabled")
            )

        def on_next() -> None:
            self.controller.next_state(rating=self.selected_rating.get())

        self.next_btn.configure(command=on_next)
        self.selected_rating.trace_add("write", update_next_state)
        update_next_state()

    def on_play(self) -> None:
        """
        Start playback with a visible study-style timeline:
        - 2-second delay first (bar moves during delay)
        - then audio starts (marker shows where that happens)
        - bar continues until the end
        """
        def on_init(total_ms: int, delay_ms: int) -> None:      
            self._timeline_total_ms = max(1, total_ms)
            self._timeline_delay_ms = delay_ms
            self.progress_bar.configure(maximum=self._timeline_total_ms)
            self.progress_bar.configure(value=0)
            self.draw_audio_start_marker()

        def on_tick(elapsed_ms: int) -> None:
            self.progress_bar.configure(value=elapsed_ms)

        def on_done() -> None:
            # Ensure the bar finishes cleanly at the end.
            self.progress_bar.configure(value=self._timeline_total_ms)

        # This handles the 2-second delay + audio playback without blocking the UI.
        self.controller.start_timeline_playback(
            self.current_file_path,
            delay_ms=2000,
            on_timeline_init=on_init,
            on_timeline_tick=on_tick,
            on_timeline_done=on_done,
        )

    def draw_audio_start_marker(self) -> None:
        """Draw a vertical marker line showing where audio begins (after the delay)."""
        self.marker_canvas.delete("all")

        width = self.marker_canvas.winfo_width()
        height = self.marker_canvas.winfo_height()
        if width <= 2 or self._timeline_total_ms <= 0:
            return

        # Position of marker = (delay / total) * width
        x = int((self._timeline_delay_ms / float(self._timeline_total_ms)) * width)
        x = max(2, min(width - 2, x))

        line_w = max(2, int(round(3 * self.controller._ui_scale)))
        self.marker_canvas.create_line(x, 2, x, height - 2, fill="#111827", width=line_w)
        self.marker_canvas.create_text(
            x + 8,
            height // 2,
            text="Audio starts here",
            anchor="w",
            fill=self.controller.COLORS["text"],
            font=self.controller.FONTS["small"],
        )

    def on_ui_scale_changed(self) -> None:
        """Grow marker band + padding when the window is large / fullscreen."""
        h = self.controller.timeline_marker_canvas_height()
        self._marker_canvas_height = h
        self.marker_canvas.configure(height=h)
        pad = max(18, int(round(22 * self.controller._ui_scale)))
        self._content.configure(padding=pad)
        self.draw_audio_start_marker()
        refresh_bar = getattr(self.progress_bar, "refresh_scale", None)
        if refresh_bar:
            refresh_bar()

    def load_trial(self, trial: dict) -> None:
        """
        Update the TrialPage to reflect the current trial state.

        We keep ONE TrialPage instance and call this before showing it.
        """
        self.selected_rating.set(0)
        self.current_file_path = trial["file_path"]

        self.block_var.set(trial["block_name"])

        # Reset the playback timeline whenever we load a new trial.
        # (So the previous trial's progress doesn't carry over.)
        try:
            self.controller.stop_timeline_playback()
        except Exception:
            pass
        self.progress_bar.configure(value=0)
        self._timeline_total_ms = 0
        self.draw_audio_start_marker()

        if trial["total_trials"] == 0:
            self.progress_var.set("No trials available (audio folders are empty).")
        else:
            self.progress_var.set(
                f"Trial {trial['overall_trial_num']} of {trial['total_trials']}"
            )

        if trial["file_path"] is None:
            self.file_var.set("File: (no audio file found)")
        else:
            self.file_var.set(f"File: {trial['file_path'].name}")
            # Preload current trial audio as soon as Tk is idle.
            self.after_idle(lambda: self.controller.preload_music_if_possible(self.current_file_path))

    def on_page_shown(self) -> None:
        if self.current_file_path is not None:
            self.controller.preload_music_if_possible(self.current_file_path)


class VisualDemoTrialPage(ttk.Frame):
    """
    Visual demo for lab presentations: same look as Phase 2 trials (green listen / red
    reproduce) but generic text (no rhythm id), playback only — no mic recording.
    Uses 12/8 R1 audio behind the scenes.
    """

    def __init__(self, parent: ttk.Frame, controller: App):
        super().__init__(parent)
        self.controller = controller

        self.exposure_file: Path | None = None
        self.test_file: Path | None = None
        self.repeats = 5
        self.rep_index = 1
        self.stage = "exposure"
        self._played = {"exposure": False, "test": False}
        self._timeline_total_ms = 0
        self._timeline_delay_ms = 2000

        content = ttk.Frame(self, padding=22)
        content.pack(expand=True, fill="both")
        self._content = content

        self.counter_var = tk.StringVar(value="")
        self.header_var = tk.StringVar(value="")
        self.sub_var = tk.StringVar(value="")

        self.header_band = ttk.Frame(content, style="Phase2Listen.TFrame", padding=(14, 14))
        self.header_band.pack(fill="x", pady=(0, 18))

        self.counter_label = ttk.Label(
            self.header_band,
            textvariable=self.counter_var,
            style="Phase2Listen.Subtitle.TLabel",
        )
        self.counter_label.pack(anchor="w", pady=(0, 8))
        self.header_label = ttk.Label(
            self.header_band,
            textvariable=self.header_var,
            style="Phase2Listen.Title.TLabel",
            justify="left",
            wraplength=900,
        )
        self.header_label.pack(anchor="w", pady=(0, 8))
        self.sub_label = ttk.Label(
            self.header_band,
            textvariable=self.sub_var,
            style="Phase2Listen.Subtitle.TLabel",
            justify="left",
            wraplength=900,
        )
        self.sub_label.pack(anchor="w")

        _timeline, self.marker_canvas, self.progress_bar = setup_playback_timeline(
            content, self.controller
        )
        self._marker_canvas_height = self.controller.timeline_marker_canvas_height()
        self.marker_canvas.bind("<Configure>", lambda _e: self.draw_audio_start_marker())

        self.play_btn = ttk.Button(content, text="Play", command=self.on_play, style="Primary.TButton")
        self.play_btn.pack(pady=(0, 18))

        self.next_step_btn = ttk.Button(
            content,
            text="Continue →",
            command=self.on_continue,
            style="Primary.TButton",
            state="disabled",
        )
        self.next_step_btn.pack(pady=(0, 6))

        nav = ttk.Frame(content)
        nav.pack(pady=(12, 0))
        ttk.Button(
            nav,
            text="← Back to Thank you",
            command=lambda: controller.show_frame(EndPage),
            style="Secondary.TButton",
        ).pack()

        self.reset_demo()

    def reset_demo(self) -> None:
        self.exposure_file, self.test_file = self.controller.visual_demo_audio_files()
        self.rep_index = 1
        self.stage = "exposure"
        self._played = {"exposure": False, "test": False}
        self.controller.stop_timeline_playback()
        self.progress_bar.configure(value=0)
        self._timeline_total_ms = 0
        self.draw_audio_start_marker()
        self.next_step_btn.configure(state="disabled")
        self.play_btn.configure(state="normal")
        self._refresh_text()
        self.after_idle(lambda: self.controller.preload_music_if_possible(self.exposure_file))

    def on_page_shown(self) -> None:
        self.controller.preload_music_if_possible(self._current_file())

    def _test_audio_ready(self) -> bool:
        return self.test_file is not None and self.test_file.exists()

    def _refresh_text(self) -> None:
        self.counter_var.set(f"{self.rep_index}/{self.repeats}")

        if self.stage == "exposure":
            self.header_var.set("Listen to the rhythm with the beat")
            self.sub_var.set("When audio ends, click Continue")
            self.header_band.configure(style="Phase2Listen.TFrame")
            self.counter_label.configure(style="Phase2Listen.Subtitle.TLabel")
            self.header_label.configure(style="Phase2Listen.Title.TLabel")
            self.sub_label.configure(style="Phase2Listen.Subtitle.TLabel")
            return

        self.header_var.set("Reproduce the beat while listening to the rhythm")
        if self._test_audio_ready():
            self.sub_var.set("When audio ends, click Continue")
        else:
            self.sub_var.set("Audio not available for this demo step.")
        self.header_band.configure(style="Phase2Record.TFrame")
        self.counter_label.configure(style="Phase2Record.Subtitle.TLabel")
        self.header_label.configure(style="Phase2Record.Title.TLabel")
        self.sub_label.configure(style="Phase2Record.Subtitle.TLabel")

    def _current_file(self) -> Path | None:
        return self.exposure_file if self.stage == "exposure" else self.test_file

    def on_play(self) -> None:
        self.next_step_btn.configure(state="disabled")
        if self._played.get(self.stage, False):
            return
        if self.stage == "test" and not self._test_audio_ready():
            return
        self._played[self.stage] = True
        self.play_btn.configure(state="disabled")

        def on_init(total_ms: int, delay_ms: int) -> None:
            self._timeline_total_ms = max(1, total_ms)
            self._timeline_delay_ms = delay_ms
            self.progress_bar.configure(maximum=self._timeline_total_ms)
            self.progress_bar.configure(value=0)
            self.draw_audio_start_marker()

        def on_tick(elapsed_ms: int) -> None:
            self.progress_bar.configure(value=elapsed_ms)

        def on_done() -> None:
            self.progress_bar.configure(value=self._timeline_total_ms)
            self.next_step_btn.configure(state="normal")

        self.controller.start_timeline_playback(
            self._current_file(),
            delay_ms=2000,
            on_timeline_init=on_init,
            on_timeline_tick=on_tick,
            on_timeline_done=on_done,
            on_audio_start=None,
        )

    def on_continue(self) -> None:
        self.controller.stop_timeline_playback()
        self.progress_bar.configure(value=0)
        self.next_step_btn.configure(state="disabled")

        if self.stage == "exposure":
            self.stage = "test"
            self._refresh_text()
            if self._test_audio_ready():
                self.play_btn.configure(state=("disabled" if self._played["test"] else "normal"))
                self.after_idle(lambda: self.controller.preload_music_if_possible(self.test_file))
            else:
                self.play_btn.configure(state="disabled")
                self.next_step_btn.configure(state="normal")
            return

        if self.rep_index < self.repeats:
            self.rep_index += 1
            self.stage = "exposure"
            self._played = {"exposure": False, "test": False}
            self.play_btn.configure(state="normal")
            self._refresh_text()
            self.after_idle(lambda: self.controller.preload_music_if_possible(self.exposure_file))
            return

        self.controller.show_frame(EndPage)

    def draw_audio_start_marker(self) -> None:
        self.marker_canvas.delete("all")
        width = self.marker_canvas.winfo_width()
        height = self.marker_canvas.winfo_height()
        if width <= 2 or self._timeline_total_ms <= 0:
            return

        x = int((self._timeline_delay_ms / float(self._timeline_total_ms)) * width)
        x = max(2, min(width - 2, x))

        line_w = max(2, int(round(3 * self.controller._ui_scale)))
        self.marker_canvas.create_line(x, 2, x, height - 2, fill="#111827", width=line_w)
        self.marker_canvas.create_text(
            x + 8,
            height // 2,
            text="Audio starts here",
            anchor="w",
            fill=self.controller.COLORS["text"],
            font=self.controller.FONTS["small"],
        )

    def on_ui_scale_changed(self) -> None:
        h = self.controller.timeline_marker_canvas_height()
        self._marker_canvas_height = h
        self.marker_canvas.configure(height=h)
        pad = max(18, int(round(22 * self.controller._ui_scale)))
        self._content.configure(padding=pad)
        w = max(600, self.controller.winfo_width())
        self.header_label.configure(wraplength=max(520, int(w * 0.82)))
        self.sub_label.configure(wraplength=max(520, int(w * 0.82)))
        self.draw_audio_start_marker()
        refresh_bar = getattr(self.progress_bar, "refresh_scale", None)
        if refresh_bar:
            refresh_bar()


class EndPage(ttk.Frame):
    def __init__(self, parent: ttk.Frame, controller: App):
        super().__init__(parent)

        content = ttk.Frame(self, padding=18)
        content.pack(expand=True)

        ttk.Label(content, text="Thank you", style="Title.TLabel").pack(pady=(0, 14))
        ttk.Label(content, text="Thanks for participating!", style="Muted.TLabel").pack(
            pady=(0, 24)
        )

        ttk.Button(
            content,
            text="Visual demo (study look) →",
            command=controller.start_visual_demo,
            style="Primary.TButton",
        ).pack(pady=(0, 18))

        nav = ttk.Frame(self)
        nav.pack(pady=(0, 10))

        ttk.Button(
            nav,
            text="← Back",
            command=lambda: controller.show_frame(TrialPage),
            style="Secondary.TButton",
        ).grid(row=0, column=0, padx=10)
        ttk.Button(nav, text="Quit", command=controller.destroy, style="Primary.TButton").grid(
            row=0, column=1, padx=10
        )

        nav.grid_columnconfigure(0, weight=1)
        nav.grid_columnconfigure(1, weight=1)
        nav.grid_anchor("center")


if __name__ == "__main__":
    app = App()
    app.mainloop()
