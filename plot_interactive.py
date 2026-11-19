"""
plot_interactive.py — Interactive behaviour for matplotlib figures

Adds to every axes of a figure:
  • Scroll to zoom around the cursor (Shift+scroll = x-axis only).
    Zooming out stops at the original view.
  • Left-click drag to pan.
  • Double-click to reset the view.
  • Hover tooltips showing the value under the cursor for bars, lines,
    vertical tick marks (vlines) and any artist tagged with set_hover_text().

The toolbar Home/Back buttons and box-zoom tool keep working; while a toolbar
tool is active, the drag-to-pan here steps aside.
"""

from __future__ import annotations

import numpy as np
import matplotlib.pyplot as plt
from matplotlib.backend_tools import Cursors
from matplotlib.collections import LineCollection
from matplotlib.container import BarContainer
from matplotlib.lines import Line2D

_ZOOM_BASE = 1.2
_HOVER_RADIUS_PX = 8
_MAX_LINE_POINTS = 20000


def set_hover_text(artists, texts) -> None:
    """Attach custom tooltip text to each artist (e.g. the bars from ax.bar)."""
    for artist, text in zip(artists, texts):
        artist._hover_text = text


def set_segment_hover_text(collection, texts) -> None:
    """Attach custom tooltip text to each segment of a LineCollection (e.g. from ax.vlines)."""
    collection._hover_texts = list(texts)


def make_interactive_all() -> None:
    """Make every currently open figure interactive."""
    for num in plt.get_fignums():
        make_interactive(plt.figure(num))


def make_interactive(fig: plt.Figure) -> None:
    """Make ``fig`` interactive (safe to call twice)."""
    if getattr(fig, "_interactive_enabled", False):
        return
    fig._interactive_enabled = True
    _Interactor(fig)


class _Interactor:
    def __init__(self, fig: plt.Figure) -> None:
        self.fig = fig
        self.canvas = fig.canvas
        self.home = {ax: (ax.get_xlim(), ax.get_ylim()) for ax in fig.axes}
        self.toolbar_home_saved = False
        self.drag = None          # active pan state
        self.highlighted = None   # (patch, original linewidth)
        self.sorted_cache = {}    # id(line) -> whether xdata is sorted

        self.tooltips = {}
        self.markers = {}
        for ax in fig.axes:
            tip = ax.annotate(
                "", xy=(0, 0), xytext=(12, 12), textcoords="offset points",
                fontsize=8, zorder=100, annotation_clip=False,
                bbox=dict(boxstyle="round,pad=0.4", fc="lightyellow", ec="gray", alpha=0.95),
            )
            tip.set_visible(False)
            self.tooltips[ax] = tip
            marker = Line2D([], [], marker="o", markersize=7, markerfacecolor="none",
                            markeredgecolor="black", markeredgewidth=1.5, zorder=99)
            marker.set_visible(False)
            ax.add_artist(marker)
            self.markers[ax] = marker

        self.canvas.mpl_connect("scroll_event", self.on_scroll)
        self.canvas.mpl_connect("button_press_event", self.on_press)
        self.canvas.mpl_connect("button_release_event", self.on_release)
        self.canvas.mpl_connect("motion_notify_event", self.on_motion)
        self.canvas.mpl_connect("axes_leave_event", lambda e: self.hide_hover())

    # ---------------------------------------------------------------- helpers

    def _toolbar_busy(self) -> bool:
        toolbar = self.canvas.toolbar
        return toolbar is not None and bool(toolbar.mode)

    def _save_toolbar_home(self) -> None:
        # Save the starting view once so the toolbar Home/Back buttons work.
        toolbar = self.canvas.toolbar
        if toolbar is not None and not self.toolbar_home_saved:
            toolbar.push_current()
            self.toolbar_home_saved = True

    # ------------------------------------------------------------- zoom / pan

    def on_scroll(self, event) -> None:
        ax = event.inaxes
        if ax not in self.home or event.xdata is None:
            return
        self._save_toolbar_home()
        self.hide_hover()

        scale = _ZOOM_BASE ** (-event.step)
        x_only = event.key is not None and "shift" in event.key
        home_x, home_y = self.home[ax]

        ax.set_xlim(*_zoom_range(ax.get_xlim(), event.xdata, scale, home_x))
        if not x_only:
            ax.set_ylim(*_zoom_range(ax.get_ylim(), event.ydata, scale, home_y))
        self.canvas.draw_idle()

    def on_press(self, event) -> None:
        ax = event.inaxes
        if ax not in self.home or event.button != 1 or self._toolbar_busy():
            return
        if event.dblclick:
            self._save_toolbar_home()
            ax.set_xlim(*self.home[ax][0])
            ax.set_ylim(*self.home[ax][1])
            self.canvas.draw_idle()
            return
        self._save_toolbar_home()
        self.hide_hover()
        self.drag = {
            "ax": ax,
            "start": (event.x, event.y),
            "xlim": ax.get_xlim(),
            "ylim": ax.get_ylim(),
            "inv": ax.transData.inverted().frozen(),
        }
        self.canvas.set_cursor(Cursors.MOVE)

    def on_release(self, event) -> None:
        if self.drag is None:
            return
        self.drag = None
        self.canvas.set_cursor(Cursors.POINTER)
        toolbar = self.canvas.toolbar
        if toolbar is not None:
            toolbar.push_current()

    def _pan(self, event) -> None:
        d = self.drag
        (x0, y0) = d["inv"].transform(d["start"])
        (x1, y1) = d["inv"].transform((event.x, event.y))
        dx, dy = x0 - x1, y0 - y1
        d["ax"].set_xlim(d["xlim"][0] + dx, d["xlim"][1] + dx)
        d["ax"].set_ylim(d["ylim"][0] + dy, d["ylim"][1] + dy)
        self.canvas.draw_idle()

    # ------------------------------------------------------------------ hover

    def on_motion(self, event) -> None:
        if self.drag is not None:
            self._pan(event)
            return
        ax = event.inaxes
        if ax not in self.home or self._toolbar_busy():
            self.hide_hover()
            return

        hit = (self._hit_bars(ax, event)
               or self._hit_vlines(ax, event)
               or self._hit_lines(ax, event)
               or self._hit_tagged_patches(ax, event))
        if hit is None:
            self.hide_hover()
            return

        text, xy, patch = hit
        self._set_highlight(patch)
        marker = self.markers[ax]
        if patch is None:
            marker.set_data([xy[0]], [xy[1]])
            marker.set_visible(True)
        else:
            marker.set_visible(False)

        tip = self.tooltips[ax]
        tip.xy = xy
        tip.set_text(text)
        # Flip the tooltip to the left of the cursor near the right edge.
        if event.x > ax.bbox.x1 - 160:
            tip.set_position((-12, 12))
            tip.set_horizontalalignment("right")
        else:
            tip.set_position((12, 12))
            tip.set_horizontalalignment("left")
        tip.set_visible(True)
        self.canvas.draw_idle()

    def hide_hover(self) -> None:
        changed = self._set_highlight(None)
        for artist in (*self.tooltips.values(), *self.markers.values()):
            if artist.get_visible():
                artist.set_visible(False)
                changed = True
        if changed:
            self.canvas.draw_idle()

    def _set_highlight(self, patch) -> bool:
        if self.highlighted is not None and self.highlighted[0] is patch:
            return False
        changed = False
        if self.highlighted is not None:
            old, lw = self.highlighted
            old.set_linewidth(lw)
            self.highlighted = None
            changed = True
        if patch is not None:
            self.highlighted = (patch, patch.get_linewidth())
            patch.set_linewidth(max(2.0, patch.get_linewidth() * 2.5))
            changed = True
        return changed

    def _hit_bars(self, ax, event):
        for container in ax.containers:
            if not isinstance(container, BarContainer):
                continue
            for patch in container.patches:
                # Zero-height bars (e.g. discarded chunks) are hoverable anywhere in their column.
                in_column = (patch.get_height() == 0
                             and patch.get_x() <= event.xdata <= patch.get_x() + patch.get_width())
                if not (in_column or patch.contains(event)[0]):
                    continue
                cx = patch.get_x() + patch.get_width() / 2
                top = patch.get_y() + patch.get_height()
                text = getattr(patch, "_hover_text", None)
                if text is None:
                    name = _tick_label_at(ax, cx) or f"{ax.get_xlabel() or 'x'}: {_fmt(cx)}"
                    text = f"{name}\n{ax.get_ylabel() or 'value'}: {_fmt(patch.get_height())}"
                return text, (cx, top), patch
        return None

    def _hit_vlines(self, ax, event):
        for coll in ax.collections:
            if not isinstance(coll, LineCollection) or not coll.get_visible():
                continue
            hit, info = coll.contains(event)
            if not hit or not len(info.get("ind", [])):
                continue
            segs = coll.get_segments()
            # Several segments can be within reach; take the closest in x.
            ind = min(info["ind"], key=lambda i: abs(segs[i][0][0] - event.xdata))
            seg = segs[ind]
            texts = getattr(coll, "_hover_texts", None)
            if texts is not None and ind < len(texts):
                name = texts[ind]
            else:
                label = coll.get_label()
                name = f"{label if label and not label.startswith('_') else 'Mark'} #{ind + 1}"
            text = f"{name}\n{ax.get_xlabel() or 'x'}: {_fmt(seg[0][0])}"
            ymid = (seg[0][1] + seg[-1][1]) / 2
            return text, (seg[0][0], ymid), None
        return None

    def _hit_lines(self, ax, event):
        best = None
        for line in ax.lines:
            if not line.get_visible() or line.get_transform() != ax.transData:
                continue
            xdata = np.asarray(line.get_xdata(), dtype=float)
            ydata = np.asarray(line.get_ydata(), dtype=float)
            if xdata.size == 0:
                continue
            idx = self._candidate_indices(line, ax, event, xdata)
            if idx.size == 0:
                continue
            pts = ax.transData.transform(np.column_stack([xdata[idx], ydata[idx]]))
            dist = np.hypot(pts[:, 0] - event.x, pts[:, 1] - event.y)
            k = int(np.nanargmin(dist))
            if dist[k] <= _HOVER_RADIUS_PX and (best is None or dist[k] < best[0]):
                best = (dist[k], line, idx[k])
        if best is None:
            return None
        _, line, i = best
        x, y = line.get_xdata()[i], line.get_ydata()[i]
        label = line.get_label()
        head = f"{label}\n" if label and not label.startswith("_") else ""
        text = (f"{head}{ax.get_xlabel() or 'x'}: {_fmt(x)}\n"
                f"{ax.get_ylabel() or 'y'}: {_fmt(y)}")
        return text, (x, y), None

    def _candidate_indices(self, line, ax, event, xdata):
        """Indices of points within hover reach in x (fast path for sorted data)."""
        key = id(line)
        if key not in self.sorted_cache:
            self.sorted_cache[key] = bool(np.all(np.diff(xdata) >= 0))
        if not self.sorted_cache[key]:
            return np.arange(xdata.size)
        inv = ax.transData.inverted()
        lo = inv.transform((event.x - _HOVER_RADIUS_PX, event.y))[0]
        hi = inv.transform((event.x + _HOVER_RADIUS_PX, event.y))[0]
        i0, i1 = np.searchsorted(xdata, [lo, hi])
        i0 = max(i0 - 1, 0)
        i1 = min(i1 + 1, xdata.size)
        step = max(1, (i1 - i0) // _MAX_LINE_POINTS)
        return np.arange(i0, i1, step)

    def _hit_tagged_patches(self, ax, event):
        for patch in ax.patches:
            text = getattr(patch, "_hover_text", None)
            if text is not None and patch.contains(event)[0]:
                return text, (event.xdata, event.ydata), None
        return None


def _zoom_range(lim, center, scale, home):
    lo, hi = lim
    new_lo = center - (center - lo) * scale
    new_hi = center + (hi - center) * scale
    # Don't let zooming out go past the original view.
    if abs(new_hi - new_lo) >= abs(home[1] - home[0]):
        return home
    return new_lo, new_hi


def _tick_label_at(ax, x) -> str | None:
    for tick, label in zip(ax.get_xticks(), ax.get_xticklabels()):
        if np.isclose(tick, x) and label.get_text():
            return label.get_text().replace("\n", " ")
    return None


def _fmt(v) -> str:
    v = float(v)
    if v == int(v) and abs(v) < 1e6:
        return str(int(v))
    return f"{v:.4g}" if abs(v) < 1 else f"{v:.2f}"
