import type { EventMarker } from "../../lib/forecastChart"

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
    <polygon points={points} fill={up ? "#52c8a0" : "#e05252"} fillOpacity={0.85} stroke="#0f0f13" strokeWidth={0.5}>
      <title>{payload.title}</title>
    </polygon>
  )
}
