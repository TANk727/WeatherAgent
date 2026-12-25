"""Minimal static SVG charts (light surface) for the report. No dependencies."""

from __future__ import annotations

import math
from html import escape

SURFACE, INK, MUTED, GRID, AXIS = "#ffffff", "#191919", "#666666", "#e7e7e7", "#c2c2c2"
BLUE, ORANGE, RED, NEUTRAL = "#257de0", "#f47230", "#dc3c3d", "#efefef"
PANEL_W, PANEL_H = 440, 260


def _text(x, y, value, size=11, fill=MUTED, anchor="middle", weight="normal"):
    return (
        f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" fill="{fill}" '
        f'text-anchor="{anchor}" font-weight="{weight}">{escape(str(value))}</text>'
    )


def document(width: float, height: float, title: str, note: str, body: list[str]) -> str:
    return "\n".join(
        [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.0f}" height="{height:.0f}" '
            f'viewBox="0 0 {width:.0f} {height:.0f}" font-family="Segoe UI, system-ui, sans-serif">',
            f'<rect width="100%" height="100%" fill="{SURFACE}"/>',
            _text(16, 24, title, 15, INK, "start", "600"),
            _text(16, 42, note, 11, MUTED, "start"),
            *body,
            "</svg>",
        ]
    )


def nice_ticks(low: float, high: float, count: int = 4) -> list[float]:
    if high <= low:
        high = low + 1
    raw = (high - low) / count
    scale = 10 ** math.floor(math.log10(raw))
    step = next(m * scale for m in (1, 2, 2.5, 5, 10) if m * scale >= raw)
    first = math.floor(low / step) * step
    ticks = [first]
    while ticks[-1] < high - 1e-9:
        ticks.append(ticks[-1] + step)
    return ticks


def panel(x0, y0, title, labels, values, kind="line", zero=False, every=1) -> list[str]:
    """One line or bar chart with a single series and its own y axis."""
    left, top, width, height = x0 + 48, y0 + 26, PANEL_W - 64, PANEL_H - 62
    low = 0 if zero or kind == "bar" else min(values)
    ticks = nice_ticks(low, max(values))
    low, high = ticks[0], ticks[-1]

    def sy(v):
        return top + height - (v - low) / (high - low) * height

    out = [_text(x0 + 48, y0 + 16, title, 12, INK, "start", "600")]
    for tick in ticks:
        out.append(f'<line x1="{left}" x2="{left + width}" y1="{sy(tick):.1f}" y2="{sy(tick):.1f}" stroke="{GRID}"/>')
        out.append(_text(left - 6, sy(tick) + 4, f"{tick:g}", anchor="end"))
    step = width / len(values)
    centres = [left + step * (i + 0.5) for i in range(len(values))]
    if kind == "bar":
        bar = max(1.0, step - 2)
        for x, v in zip(centres, values):
            out.append(f'<rect x="{x - bar / 2:.1f}" y="{sy(v):.1f}" width="{bar:.1f}" height="{max(0, sy(low) - sy(v)):.1f}" fill="{BLUE}"/>')
    else:
        points = " ".join(f"{x:.1f},{sy(v):.1f}" for x, v in zip(centres, values))
        out.append(f'<polyline points="{points}" fill="none" stroke="{BLUE}" stroke-width="2" stroke-linejoin="round"/>')
    out.append(f'<line x1="{left}" x2="{left + width}" y1="{sy(low):.1f}" y2="{sy(low):.1f}" stroke="{AXIS}"/>')
    for i in range(0, len(labels), every):
        out.append(_text(centres[i], top + height + 16, labels[i]))
    return out


def small_multiples(title: str, note: str, panels: list[dict], columns: int = 2) -> str:
    rows = math.ceil(len(panels) / columns)
    body = []
    for i, spec in enumerate(panels):
        body += panel(16 + (i % columns) * PANEL_W, 52 + (i // columns) * PANEL_H, **spec)
    return document(columns * PANEL_W + 32, rows * PANEL_H + 60, title, note, body)


def _mix(a: str, b: str, share: float) -> str:
    pairs = (a[1:3], b[1:3]), (a[3:5], b[3:5]), (a[5:7], b[5:7])
    return "#" + "".join(f"{round(int(p, 16) + (int(q, 16) - int(p, 16)) * share):02x}" for p, q in pairs)


def heatmap(title: str, note: str, names: list[str], matrix: list[list[float]]) -> str:
    """Correlation matrix: diverging blue/red with a neutral midpoint."""
    cell, left, top = 44, 120, 150
    body = []
    for i, name in enumerate(names):
        body.append(_text(left - 8, top + i * cell + cell / 2 + 4, name, anchor="end"))
        x = left + i * cell + cell / 2
        body.append(f'<g transform="translate({x:.1f},{top - 8}) rotate(-55)">{_text(0, 0, name, anchor="start")}</g>')
        for j, value in enumerate(matrix[i]):
            fill = _mix(NEUTRAL, BLUE if value >= 0 else RED, min(1.0, abs(value)))
            body.append(f'<rect x="{left + j * cell + 1}" y="{top + i * cell + 1}" width="{cell - 2}" height="{cell - 2}" fill="{fill}"/>')
            ink = "#ffffff" if abs(value) > 0.6 else INK
            body.append(_text(left + j * cell + cell / 2, top + i * cell + cell / 2 + 4, f"{value:.2f}", 10, ink))
    size = len(names) * cell
    return document(left + size + 40, top + size + 20, title, note, body)


def wind_rose(title: str, note: str, roses: list[tuple[str, list[float]]]) -> str:
    """Share of hours by the direction the wind comes from."""
    radius, width = 110, 280
    peak = max(max(shares) for _, shares in roses)
    ticks = nice_ticks(0, peak, 3)
    body = []
    for index, (label, shares) in enumerate(roses):
        cx, cy = 16 + index * width + width / 2, 205
        body.append(_text(cx, 68, label, 12, INK, weight="600"))
        for tick in ticks[1:]:
            r = radius * tick / ticks[-1]
            body.append(f'<circle cx="{cx}" cy="{cy}" r="{r:.1f}" fill="none" stroke="{GRID}"/>')
        for i, share in enumerate(shares):
            r = radius * share / ticks[-1]
            half = 180 / len(shares) - 1
            centre = i * 360 / len(shares)
            ends = [
                (cx + r * math.sin(math.radians(a)), cy - r * math.cos(math.radians(a)))
                for a in (centre - half, centre + half)
            ]
            body.append(
                f'<path d="M{cx},{cy} L{ends[0][0]:.1f},{ends[0][1]:.1f} '
                f'A{r:.1f},{r:.1f} 0 0 1 {ends[1][0]:.1f},{ends[1][1]:.1f} Z" fill="{BLUE}"/>'
            )
        for letter, dx, dy in (("N", 0, -1), ("E", 1, 0), ("S", 0, 1), ("W", -1, 0)):
            body.append(_text(cx + dx * (radius + 12), cy + dy * (radius + 12) + 4, letter))
        body.append(_text(cx, cy + radius + 40, f"outer ring {ticks[-1]:.0%} of hours"))
    return document(len(roses) * width + 32, 370, title, note, body)
