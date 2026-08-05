/**
 * TS mirror of the `:root` token block in src/index.css. Keep the two in sync.
 *
 * This file exists because several places build colours by string
 * concatenation — SVG markers assembled as strings, Recharts props — and
 * `var(--app-accent)22` silently renders as transparent rather than failing.
 * So alpha variants are named here explicitly instead of being concatenated.
 */

/* ── Surfaces ── */
export const BG = "#f6f5f2"
export const PANEL = "#eae8e3"
export const SURFACE = "#fbfaf8"
export const CARD = "#ffffff"

/* ── Borders ── */
export const BORDER = "#e4e2dc"
export const BORDER_SUBTLE = "#d5d1c9"
export const TRACK = "#e6e4df"

/* ── Text ── */
export const TEXT_HEADING = "#16181d"
export const TEXT_PRIMARY = "#1e2126"
export const TEXT_BODY = "#262a31"
export const TEXT_SECONDARY = "#5a6371"
export const TEXT_MUTED = "#6b7280"

/* ── The one accent ── */
export const ACCENT = "#3f62a8"
export const ACCENT_SOFT = "#eaeef7"
export const ACCENT_BORDER = "#c3d0e8"

/* ── Market direction — hue is the datum here ── */
export const UP = "#1f7357"
export const UP_SOFT = "#e8f2ed"
export const UP_BORDER = "#b8d6c8"
export const DOWN = "#a83a37"
export const DOWN_SOFT = "#f8ebea"
export const DOWN_BORDER = "#e3c2c0"
export const FLAT = TEXT_MUTED

/* ── Severity — one sequential ramp, all AA on white ── */
export const SEV_1 = "#6b7280"
export const SEV_2 = "#8a6a20"
export const SEV_3 = "#9a4f26"
export const SEV_4 = "#99332f"

/* ── Markers (see MapView + category.tsx) ── */
export const MARKER_HALO = "rgba(255, 255, 255, 0.90)"
export const MARKER_PLATE = "rgba(255, 255, 255, 0.93)"
export const MARKER_SHADOW = "0 1px 2px rgba(28, 31, 36, 0.26)"
export const MARKER_SHADOW_SELECTED = "0 1px 3px rgba(28, 31, 36, 0.30)"
export const MARKER_GLOW_SELECTED = "0 0 5px rgba(63, 98, 168, 0.45)"
export const MARKER_RING_SELECTED = "rgba(63, 98, 168, 0.28)"
export const MARKER_BOX_SHADOW = "0 1px 3px rgba(28, 31, 36, 0.22)"

/* ── Chart chrome — shared by the 7 Recharts surfaces ── */
export const CHART_GRID = "#ece9e4"
export const CHART_AXIS = "#d8d5ce"
export const CHART_TICK = "#6b7280"
export const CHART_REF = "#c9c5bd"
export const CHART_VOLUME = "#e9e6e0"
export const CHART_FIT = "#8a6a20"
export const CHART_SERIES = ACCENT
export const CHART_TOOLTIP_BORDER = "#dcd9d2"
export const CHART_TOOLTIP_SHADOW = "0 6px 20px rgba(30, 33, 38, 0.10)"

/** Spread into Recharts <XAxis>/<YAxis>. */
export const AXIS_PROPS = {
  stroke: CHART_AXIS,
  tick: { fill: CHART_TICK, fontSize: 10 },
} as const

/** Spread into Recharts <Tooltip>. */
export const TOOLTIP_PROPS = {
  contentStyle: {
    background: CARD,
    border: `1px solid #dcd9d2`,
    borderRadius: 6,
    fontSize: 11,
    boxShadow: "0 6px 20px rgba(30, 33, 38, 0.10)",
  },
  labelStyle: { color: CHART_TICK },
  itemStyle: { color: TEXT_PRIMARY },
} as const

/**
 * IndicatorsLineChart is the one legitimate exception to the near-monochrome
 * rule — 6 overlaid series can't be told apart by shape. Low-chroma set, and
 * the chart pairs it with dash patterns as a redundant channel.
 */
export const SERIES = {
  spy: "#3f62a8",
  gold: "#8a6a20",
  oil: "#9a4f26",
  usd: "#2f7160",
  btc: "#6b5b8f",
  vix: "#a03c3c",
} as const
