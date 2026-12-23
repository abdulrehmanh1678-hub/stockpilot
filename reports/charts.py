"""A bar chart as plain SVG shapes, so pages need no chart library and no inline script."""

import math
from decimal import Decimal

WIDTH, HEIGHT = 720, 220
LEFT, RIGHT, TOP, BOTTOM = 56, 14, 12, 26


def nice_step(top, ticks=4):
    """A round gap between grid lines: 1, 2 or 5 times a power of ten."""
    if top <= 0:
        return Decimal(1)
    raw = Decimal(top) / ticks
    size = Decimal(10) ** raw.adjusted()
    return next(size * step for step in (1, 2, 5, 10) if size * step >= raw)


def short(value):
    if value >= 1000 and value % 100 == 0:
        return f"{(value / 1000).normalize():f}k"
    return f"{value.normalize():f}"


def daily_bars(rows):
    """Bars for rows with a date ``label`` and ``revenue``. A day with net refunds shows as empty."""
    top = max((row.revenue for row in rows), default=Decimal(0))
    step = nice_step(top)
    lines = max(1, math.ceil(top / step))
    ceiling = step * lines
    plot_height, plot_width = HEIGHT - TOP - BOTTOM, WIDTH - LEFT - RIGHT
    base = TOP + plot_height
    slot = plot_width / max(1, len(rows))
    bar_width = min(24, max(2, slot - 2) if slot < 12 else slot * 0.62)
    label_every = max(1, math.ceil(len(rows) / 7))
    bars = []
    for index, row in enumerate(rows):
        height = float(max(row.revenue, Decimal(0)) / ceiling) * plot_height
        x, y = LEFT + slot * index + (slot - bar_width) / 2, base - height
        curve = min(4, bar_width / 2, height)
        path = (
            f"M{x:.1f} {base:.1f}V{y + curve:.1f}Q{x:.1f} {y:.1f} {x + curve:.1f} {y:.1f}"
            f"H{x + bar_width - curve:.1f}Q{x + bar_width:.1f} {y:.1f} {x + bar_width:.1f} {y + curve:.1f}V{base:.1f}Z"
        )
        bars.append(
            {
                "row": row,
                "path": path if height > 0 else "",
                "slot_x": f"{LEFT + slot * index:.1f}",
                "slot_width": f"{slot:.1f}",
                "middle": f"{LEFT + slot * (index + 0.5):.1f}",
                "labelled": (len(rows) - 1 - index) % label_every == 0,
            }
        )
    grid = [{"y": f"{base - plot_height * n / lines:.1f}", "label": short(Decimal(step * n))} for n in range(lines + 1)]
    return {
        "bars": bars,
        "grid": grid,
        "width": WIDTH,
        "height": HEIGHT,
        "left": LEFT,
        "right": WIDTH - RIGHT,
        "top": TOP,
        "plot_height": plot_height,
        "label_y": HEIGHT - 8,
    }
