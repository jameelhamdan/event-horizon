import type { EventMarker } from "../../lib/forecastChart"
import { CARD, DOWN, UP } from "@/lib/theme"

// Triangle above the line pointing up (green, weight >= 0) or below pointing down (red).
export default function EventMarkerShape(props: { cx?: number; cy?: number; payload?: EventMarker }) {
  const { cx, cy, payload } = props
  if (cx == null || cy == null || !payload) return <g />
  const s = payload.size
  const up = payload.weight >= 0
  const y = up ? cy - 6 : cy + 6
  const points = up
    ? `${cx},${y - s} ${cx - s * 0.9},${y} ${cx + s * 0.9},${y}`
    : `${cx},${y + s} ${cx - s * 0.9},${y} ${cx + s * 0.9},${y}`
  return (
    <polygon points={points} fill={up ? UP : DOWN} fillOpacity={0.85} stroke={CARD} strokeWidth={0.5}>
      <title>{payload.title}</title>
    </polygon>
  )
}
