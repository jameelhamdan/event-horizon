// Pure chart-data helpers shared by SymbolDetail's main chart and ForecastChart's
// secondary (forecast-panel) chart, so both surface the same event markers and
// forward-projection tail instead of drifting apart.
import { eventTime, symbolWeight } from "./pressure"
import type { EventSummary, Forecast } from "../types"

export interface EventMarker {
  t: number
  value: number
  weight: number
  title: string
  size: number
}

// TradingView-style news flags: each routed event pinned on the price line at its event time,
// green ▲ / red ▼ by weight sign, sized by |weight| × intensity. Capped to the strongest 40.
export function buildEventMarkers(
  events: EventSummary[], symbol: string, data: { t: number; value?: number }[], lang: string,
): EventMarker[] {
  if (data.length === 0) return []
  const t0 = data[0].t
  const t1 = data[data.length - 1].t
  const markers: EventMarker[] = []
  for (const e of events) {
    const weight = symbolWeight(e, symbol)
    if (weight === 0) continue
    const t = eventTime(e)
    if (t < t0 || t > t1) continue
    // Price at the nearest plotted point, so the marker sits on the line.
    let lo = 0
    let hi = data.length - 1
    while (hi - lo > 1) {
      const mid = (lo + hi) >> 1
      if (data[mid].t <= t) lo = mid
      else hi = mid
    }
    const nearest = Math.abs(data[lo].t - t) <= Math.abs(data[hi].t - t) ? data[lo] : data[hi]
    if (nearest.value == null) continue
    const intensity = e.avg_intensity ?? 0.5
    markers.push({
      t,
      value: nearest.value,
      weight,
      title: (lang === "ar" && e.title_ar ? e.title_ar : e.title) + ` (${weight >= 0 ? "+" : ""}${weight.toFixed(2)})`,
      size: 4 + Math.min(Math.abs(weight) * (0.5 + intensity), 1.5) * 4,
    })
  }
  return markers.sort((a, b) => Math.abs(b.weight) - Math.abs(a.weight)).slice(0, 40)
}

export interface ForecastTailPoint {
  t: number
  projection?: number
  band?: [number, number]
}

/** Anchors the forecast's forward projection to the last real point and appends
 * one future point carrying the projected price + confidence band. `value` is
 * left unset on the future point so the solid price line stops at "today" and
 * only the dashed projection continues. */
export function appendForecastTail<T extends { t: number; value?: number }>(
  points: T[], forecast: Forecast | null | undefined,
): (T & Partial<ForecastTailPoint>)[] {
  const pts: (T & Partial<ForecastTailPoint>)[] = [...points]
  if (forecast && forecast.predicted_price != null && pts.length > 0) {
    const last = pts[pts.length - 1]
    last.projection = last.value
    const future = new Date(forecast.as_of_date)
    future.setDate(future.getDate() + forecast.horizon_days)
    pts.push({
      t: future.getTime(),
      projection: forecast.predicted_price,
      band: forecast.band_low != null && forecast.band_high != null
        ? [forecast.band_low, forecast.band_high]
        : undefined,
    } as T & Partial<ForecastTailPoint>)
  }
  return pts
}

/** Same anchor idea as `appendForecastTail`, but widens across every horizon the
 * model actually serves (currently 1d + 5d, `FORECAST_HORIZONS_DAYS`) instead of
 * jumping straight to one future point — a real, multi-checkpoint cone built only
 * from genuine model outputs, not an interpolated/invented shape. The anchor point
 * gets a zero-width band (`[value, value]`) so the shaded area starts as a point
 * and visibly widens toward each further-out, wider-banded horizon. */
export function appendForecastCone<T extends { t: number; value?: number }>(
  points: T[], forecasts: Forecast[] | null | undefined,
): (T & Partial<ForecastTailPoint>)[] {
  const pts: (T & Partial<ForecastTailPoint>)[] = [...points]
  const usable = (forecasts ?? [])
    .filter((f) => f.predicted_price != null)
    .sort((a, b) => a.horizon_days - b.horizon_days)
  if (usable.length === 0 || pts.length === 0) return pts

  const last = pts[pts.length - 1]
  last.projection = last.value
  if (last.value != null) last.band = [last.value, last.value]

  for (const f of usable) {
    const future = new Date(f.as_of_date)
    future.setDate(future.getDate() + f.horizon_days)
    pts.push({
      t: future.getTime(),
      projection: f.predicted_price,
      band: f.band_low != null && f.band_high != null ? [f.band_low, f.band_high] : undefined,
    } as T & Partial<ForecastTailPoint>)
  }
  return pts
}
