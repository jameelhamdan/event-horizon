import type { ComponentType } from "react"
import type { Category } from "../types"

import {
  ACCENT,
  MARKER_GLOW_SELECTED,
  MARKER_HALO,
  MARKER_SHADOW,
  MARKER_SHADOW_SELECTED,
  SEV_1,
  SEV_2,
  SEV_3,
  SEV_4,
} from "@/lib/theme"

type ShapeProps = { size?: number; color?: string }

export function TriangleShape({ size = 16, color = "currentColor" }: ShapeProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" style={{ display: "block", flexShrink: 0 }}>
      <polygon points="16,2 30,28 2,28" fill={color} />
    </svg>
  )
}

export function DiamondShape({ size = 16, color = "currentColor" }: ShapeProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" style={{ display: "block", flexShrink: 0 }}>
      <polygon points="16,2 30,16 16,30 2,16" fill={color} />
    </svg>
  )
}

export function StarShape({ size = 16, color = "currentColor" }: ShapeProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" style={{ display: "block", flexShrink: 0 }}>
      <polygon points="16,2 19,13 30,16 19,19 16,30 13,19 2,16 13,13" fill={color} />
    </svg>
  )
}

export function SquareShape({ size = 16, color = "currentColor" }: ShapeProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" style={{ display: "block", flexShrink: 0 }}>
      <rect x="3" y="3" width="26" height="26" rx="3" fill={color} />
    </svg>
  )
}

export function CircleShape({ size = 16, color = "currentColor" }: ShapeProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" style={{ display: "block", flexShrink: 0 }}>
      <circle cx="16" cy="16" r="13" fill={color} />
    </svg>
  )
}

export function HexagonShape({ size = 16, color = "currentColor" }: ShapeProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" style={{ display: "block", flexShrink: 0 }}>
      <polygon points="16,2 28,9 28,23 16,30 4,23 4,9" fill={color} />
    </svg>
  )
}

export function PlusShape({ size = 16, color = "currentColor" }: ShapeProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32">
      <polygon
        points="12,2 20,2 20,12 30,12 30,20 20,20 20,30 12,30 12,20 2,20 2,12 12,12"
        fill={color}
      />
    </svg>
  )
}

export function RingShape({ size = 16, color = "currentColor" }: ShapeProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" style={{ display: "block", flexShrink: 0 }}>
      <circle cx="16" cy="16" r="13" fill={color} opacity={0.35} />
      <circle cx="16" cy="16" r="7" fill={color} />
    </svg>
  )
}

export const CATEGORY_SHAPE: Record<Category, ComponentType<ShapeProps>> = {
  conflict: TriangleShape,
  disaster: StarShape,
  economic: CircleShape,
  political: SquareShape,
  health: HexagonShape,
  general: RingShape,
  // legacy
  protest: DiamondShape,
  crime: PlusShape,
}

export function categoryShapeComponent(cat: string): ComponentType<ShapeProps> {
  return (CATEGORY_SHAPE as Record<string, ComponentType<ShapeProps>>)[cat] ?? RingShape
}

const SHAPE_PATHS: Record<string, (color: string, stroke: string) => string> = {
  conflict: (c, s) => `<polygon points="16,2 30,28 2,28" fill="${c}" ${s}/>`,
  protest: (c, s) => `<polygon points="16,2 30,16 16,30 2,16" fill="${c}" ${s}/>`,
  disaster: (c, s) =>
    `<polygon points="16,2 19,13 30,16 19,19 16,30 13,19 2,16 13,13" fill="${c}" ${s}/>`,
  political: (c, s) => `<rect x="3" y="3" width="26" height="26" rx="3" fill="${c}" ${s}/>`,
  economic: (c, s) => `<circle cx="16" cy="16" r="13" fill="${c}" ${s}/>`,
  health: (c, s) => `<polygon points="16,2 28,9 28,23 16,30 4,23 4,9" fill="${c}" ${s}/>`,
  crime: (c, s) => `<polygon points="12,2 20,2 20,12 30,12 30,20 20,20 20,30 12,30 12,20 2,20 2,12 12,12" fill="${c}" ${s}/>`,
  general: (c, _) =>
    `<circle cx="16" cy="16" r="13" fill="${c}" opacity="0.4"/><circle cx="16" cy="16" r="7" fill="${c}"/>`,
}

export function categoryShapeSvg(
  category: string,
  size: number,
  color: string,
  selected: boolean,
): string {
  // The white halo stays and gets *stronger* on a light basemap: its job flips
  // from "lift off black" to "separate the marker from Positron's roads and
  // labels, and from its neighbours". Selection moves to the accent, since a
  // white ring means nothing on white.
  const stroke = selected
    ? `stroke="${ACCENT}" stroke-width="2.5"`
    : `stroke="${MARKER_HALO}" stroke-width="1"`
  const shadow = selected
    ? `drop-shadow(${MARKER_GLOW_SELECTED}) drop-shadow(${MARKER_SHADOW_SELECTED})`
    : `drop-shadow(${MARKER_SHADOW})`
  const path = (SHAPE_PATHS[category] ?? SHAPE_PATHS.general)(color, stroke)
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${size}" height="${size}" viewBox="0 0 32 32" style="display:block;filter:${shadow};cursor:pointer">${path}</svg>`
}

/**
 * The original hue identities, re-tuned for a light ground. The dark theme's
 * values are too light to reuse here — #e0c852 is 1.9:1 on white and #52c8a0
 * is 2.1:1, so a badge label in them would be unreadable. These sit at
 * ~4.6-5.2:1: still clearly six different colours, dark enough to set text in.
 * Shape (see CATEGORY_SHAPE) remains a redundant second channel.
 */
export const CATEGORY_COLOR: Record<Category, string> = {
  conflict: "#c2423c",
  disaster: "#946618",
  economic: "#2b7c60",
  political: "#466cbc",
  health: "#28778d",
  general: "#6b6e73",
  // legacy
  protest: "#a85920",
  crime: "#9c4a9c",
}

export function categoryColor(cat: string): string {
  return (
    (CATEGORY_COLOR as Record<string, string>)[cat] ?? CATEGORY_COLOR.general
  )
}

export function categoryIcon(
  cat: string
): ComponentType<{ size?: number; color?: string }> {
  return categoryShapeComponent(cat)
}

/**
 * Green through amber to red, but monotonic in darkness as well as hue, so it
 * still reads as one rising quantity rather than four unrelated states. Every
 * stop is AA on white, so the same value serves the bar fill and the label.
 */
export function intensityColor(v: number): string {
  if (v > 0.7) return SEV_4
  if (v > 0.4) return SEV_3
  if (v > 0.2) return SEV_2
  return SEV_1
}
