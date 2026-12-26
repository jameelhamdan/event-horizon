"use client"

import "maplibre-gl/dist/maplibre-gl.css"
import { maplibreGL } from "@maplibre/maplibre-gl-leaflet"
import { setWorkerUrl } from "maplibre-gl"
// MapLibre 6 looks for its worker next to its own file, which no longer exists
// once Vite has bundled it. Without this the map stays blank in production.
import workerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url"
import { useEffect, useState } from "react"
import { TileLayer, useMap } from "react-leaflet"

setWorkerUrl(workerUrl)

// OpenFreeMap (openfreemap.org) — public vector-tile instance: no API key, no
// account, no request cap, commercial use explicitly allowed, and the whole
// stack is open source so we can self-host the same style if the public
// instance ever goes away. This replaces CARTO's basemap CDN, whose free tier
// is metered and licensed for non-commercial use.
//
// "positron" is the same light design the marker palette in MapView was tuned
// against, so the swap is visually a no-op.
const STYLE_URL = "https://tiles.openfreemap.org/styles/positron"

// Raster fallback for clients without WebGL, where MapLibre renders nothing at
// all. Kept licence-clean: OSM's own tiles rather than another metered CDN.
const RASTER_FALLBACK_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
const RASTER_FALLBACK_ATTRIBUTION =
  '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'

function hasWebGL(): boolean {
  try {
    const canvas = document.createElement("canvas")
    return Boolean(
      canvas.getContext("webgl2") ?? canvas.getContext("webgl")
    )
  } catch {
    return false
  }
}

/**
 * OpenFreeMap vector basemap as a Leaflet layer.
 *
 * Attribution is not passed explicitly: the maplibre-gl-leaflet binding reads
 * it off the style's resolved TileJSON on load and pushes it into Leaflet's
 * own attribution control, which is what OpenFreeMap's terms require.
 */
export default function VectorBasemap() {
  const map = useMap()
  // Built once, during render rather than in the effect below: constructing the
  // layer does not touch the DOM or create a WebGL context (that happens in
  // onAdd), so this is the cheap place to discover that MapLibre is unusable
  // and commit to the raster fallback without a second render pass.
  const [layer] = useState(() => {
    if (!hasWebGL()) return null
    try {
      return maplibreGL({ style: STYLE_URL })
    } catch {
      return null
    }
  })

  useEffect(() => {
    if (!layer) return
    layer.addTo(map)
    return () => {
      map.removeLayer(layer)
    }
  }, [map, layer])

  if (!layer) {
    return (
      <TileLayer
        attribution={RASTER_FALLBACK_ATTRIBUTION}
        url={RASTER_FALLBACK_URL}
      />
    )
  }
  return null
}
