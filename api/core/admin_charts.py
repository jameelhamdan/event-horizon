"""SVG rendering for the ops dashboard's activity charts.

No JS charting library exists anywhere in this repo (the React frontend's
Recharts dep doesn't reach the Django admin), so these draw directly in
Python rather than pulling in a new client-side dependency. Each chart gets
its own single y-axis — events and article-processing volume differ by
orders of magnitude, so per the dataviz method they're two charts, not one
chart with two y-scales (a dual axis conflates two different scales into one
misleading line). Data assembly lives in ``admin_dashboard.panels.activity_chart``;
this module only turns already-bucketed series into `<svg>` markup.
"""

# EventCategory value -> swatch color. Legacy 'protest'/'crime' get colors too
# since old data still carries them (see EventCategory in core/models.py).
_CATEGORY_COLORS = {
    'conflict': '#e05252',
    'disaster': '#e0a052',
    'economic': '#5cb85c',
    'political': '#79aec8',
    'health': '#b19cd9',
    'general': '#8b93a0',
    'protest': '#d9c74a',
    'crime': '#c9648c',
}
_ARTICLES_LINE_COLOR = '#e8e8e8'
# Annotated/refined slots — validated as a categorical pair against this
# dashboard's dark chart surface (scripts/validate_palette.js in the dataviz
# skill: lightness band, chroma floor, CVD separation, contrast all pass).
_ANNOTATED_COLOR = '#3987e5'
_REFINED_COLOR = '#d95926'

_CHART_W, _CHART_H = 900, 260
_CHART_PAD_L, _CHART_PAD_R, _CHART_PAD_T, _CHART_PAD_B = 40, 40, 10, 26
_PLOT_W = _CHART_W - _CHART_PAD_L - _CHART_PAD_R
_PLOT_H = _CHART_H - _CHART_PAD_T - _CHART_PAD_B


def _px(i, n):
    return _CHART_PAD_L + (_PLOT_W * i / (n - 1) if n > 1 else _PLOT_W / 2)


def _py(v, scale):
    return _CHART_PAD_T + _PLOT_H - (_PLOT_H * v / scale)


def _nice_max(v):
    import math
    v = max(v, 1)
    magnitude = 10 ** max(len(str(int(v))) - 1, 0)
    return int(math.ceil(v / magnitude) * magnitude) or 1


def _chart_svg_open(aria_label):
    return f'<svg viewBox="0 0 {_CHART_W} {_CHART_H}" class="ops-chart-svg" role="img" aria-label="{aria_label}">'


def _chart_gridlines(y_max):
    """Single left-axis gridlines + labels (0/25/50/75/100%)."""
    parts = []
    for frac in (0, 0.25, 0.5, 0.75, 1.0):
        gy = _py(y_max * frac, y_max)
        parts.append(
            f'<line x1="{_CHART_PAD_L}" y1="{gy:.1f}" x2="{_CHART_W - _CHART_PAD_R}" y2="{gy:.1f}" '
            f'class="ops-chart-gridline"/>'
        )
        parts.append(
            f'<text x="{_CHART_PAD_L - 6}" y="{gy:.1f}" class="ops-chart-axis-label" '
            f'text-anchor="end" dominant-baseline="middle">{int(y_max * frac)}</text>'
        )
    return parts


def _chart_x_labels(labels):
    """X-axis labels, thinned to roughly one per year over a 10y window."""
    from django.utils.html import escape
    n = len(labels)
    step = max(1, n // 10)
    return [
        f'<text x="{_px(i, n):.1f}" y="{_CHART_H - 6}" class="ops-chart-axis-label" '
        f'text-anchor="middle">{escape(labels[i])}</text>'
        for i in range(0, n, step)
    ]


def _chart_hover_rects(n, tooltip_lines):
    """One transparent full-height rect per bucket (drawn last, on top),
    spanning the midpoints to its neighbors, each carrying that month's
    breakdown in a data-tooltip attribute — the tiny JS snippet in
    dashboard.html positions a div from it on mousemove. tooltip_lines is a
    list (one per bucket) of list[str]."""
    from django.utils.html import escape
    plot_left, plot_right = _CHART_PAD_L, _CHART_W - _CHART_PAD_R
    parts = []
    for i in range(n):
        x_left = plot_left if i == 0 else (_px(i - 1, n) + _px(i, n)) / 2
        x_right = plot_right if i == n - 1 else (_px(i, n) + _px(i + 1, n)) / 2
        tooltip = escape('\n'.join(tooltip_lines[i]))
        parts.append(
            f'<rect x="{x_left:.1f}" y="{_CHART_PAD_T}" width="{(x_right - x_left):.1f}" '
            f'height="{_PLOT_H:.1f}" class="ops-chart-hover" data-tooltip="{tooltip}"/>'
        )
    return parts


def _stacked_area_path(counts, base, n, y_max):
    """One <path> for a stacked-area layer sitting on top of ``base`` (the
    running cumulative from lower layers). Returns (path_d, new_base)."""
    top = [base[i] + counts[i] for i in range(n)]
    pts_top = [(_px(i, n), _py(top[i], y_max)) for i in range(n)]
    pts_bottom = [(_px(i, n), _py(base[i], y_max)) for i in range(n)][::-1]
    d = 'M ' + ' L '.join(f'{x:.1f},{y:.1f}' for x, y in pts_top + pts_bottom) + ' Z'
    return d, top


def render_events_chart_svg(labels, categories, series, category_labels):
    """Stacked-area SVG, one axis (events per month, by category)."""
    from django.utils.safestring import mark_safe

    n = len(labels)
    if not n:
        return mark_safe('')

    event_totals = [sum(series[c][i] for c in categories) for i in range(n)] if categories else [0] * n
    y_max = _nice_max(max(event_totals))

    parts = [_chart_svg_open('Events per month by category')]
    parts += _chart_gridlines(y_max)

    cum = [0] * n
    for c in categories:
        d, cum = _stacked_area_path(series[c], cum, n, y_max)
        color = _CATEGORY_COLORS.get(c, '#666')
        parts.append(f'<path d="{d}" fill="{color}" fill-opacity="0.75" stroke="{color}" stroke-width="1"/>')

    parts += _chart_x_labels(labels)

    tooltip_lines = []
    for i in range(n):
        lines = [labels[i]]
        for c in categories:
            v = series[c][i]
            if v:
                lines.append(f'{category_labels[c]}: {v}')
        tooltip_lines.append(lines)
    parts += _chart_hover_rects(n, tooltip_lines)

    parts.append('</svg>')
    return mark_safe(''.join(parts))


def render_processing_chart_svg(labels, annotated_counts, refined_counts, article_counts):
    """Stacked-area (Annotated + Refined — both terminal "fully analysed"
    states, see Article states below) with a total-ingested reference line,
    one axis (article count — same unit across all three series)."""
    from django.utils.safestring import mark_safe

    n = len(labels)
    if not n:
        return mark_safe('')

    y_max = _nice_max(max(article_counts) if article_counts else 0)

    parts = [_chart_svg_open('Articles processed per month by pipeline stage, vs. total ingested')]
    parts += _chart_gridlines(y_max)

    cum = [0] * n
    for counts, color in ((annotated_counts, _ANNOTATED_COLOR), (refined_counts, _REFINED_COLOR)):
        d, cum = _stacked_area_path(counts, cum, n, y_max)
        parts.append(f'<path d="{d}" fill="{color}" fill-opacity="0.75" stroke="{color}" stroke-width="1"/>')

    line_pts = [(_px(i, n), _py(v, y_max)) for i, v in enumerate(article_counts)]
    line_d = 'M ' + ' L '.join(f'{x:.1f},{y:.1f}' for x, y in line_pts)
    parts.append(f'<path d="{line_d}" fill="none" stroke="{_ARTICLES_LINE_COLOR}" stroke-width="2" stroke-dasharray="4 3"/>')

    parts += _chart_x_labels(labels)

    tooltip_lines = [
        [labels[i], f'Annotated: {annotated_counts[i]}', f'Refined: {refined_counts[i]}',
         f'Ingested: {article_counts[i]}']
        for i in range(n)
    ]
    parts += _chart_hover_rects(n, tooltip_lines)

    parts.append('</svg>')
    return mark_safe(''.join(parts))
