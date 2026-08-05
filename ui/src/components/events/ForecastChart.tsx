'use client'

import { useEffect, useMemo, useState } from "react"
import {
  ComposedChart, Area, Line, Scatter, XAxis, YAxis, Tooltip, ResponsiveContainer, CartesianGrid,
} from "recharts"
import { fetchPriceBars } from "../../api/streams"
import { useLanguage } from "../../contexts/LanguageContext"
import { buildEventMarkers, appendForecastTail } from "../../lib/forecastChart"
import EventMarkerShape from "../markets/EventMarkerShape"
import type { Forecast, PriceBar, EventSummary } from "../../types"
import { CARD, CHART_AXIS, CHART_GRID, CHART_SERIES, CHART_TICK, CHART_TOOLTIP_BORDER, DOWN, FLAT, TEXT_PRIMARY, UP } from "@/lib/theme"

interface ForecastChartProps {
  symbol: string
  forecast?: Forecast | null
  height?: number
  /** Routed events for this symbol — rendered as ▲▼ markers on the price line, same as SymbolDetail. */
  events?: EventSummary[]
}

interface ChartPoint {
  t: number
  value?: number
  projection?: number
  band?: [number, number]
}

// Daily close line (from PriceBar) + a dashed forward projection to the forecast horizon, with
// a shaded confidence band, event markers, and the rationale sentence — mirrors SymbolDetail's
// main chart (via shared lib/forecastChart.ts helpers) so both surfaces explain moves the same way.
export default function ForecastChart({ symbol, forecast, height = 220, events = [] }: ForecastChartProps) {
  const { t, lang } = useLanguage()
  const [bars, setBars] = useState<PriceBar[]>([])
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    fetchPriceBars(symbol, { limit: 180 })
      .then((res) => { if (!cancelled) setBars(res.results) })
      .catch(() => { if (!cancelled) setBars([]) })
      .finally(() => { if (!cancelled) setLoading(false) })
    return () => { cancelled = true }
  }, [symbol])

  const points: ChartPoint[] = useMemo(
    () => bars.map((b) => ({ t: new Date(b.date).getTime(), value: b.close })),
    [bars],
  )
  const data = useMemo(() => appendForecastTail(points, forecast), [points, forecast])
  const markers = useMemo(() => buildEventMarkers(events, symbol, points, lang), [events, symbol, points, lang])

  if (loading) return <p className="py-6 text-center text-xs text-app-text-muted">{symbol}…</p>
  if (bars.length === 0)
    return <p className="py-6 text-center text-xs text-app-text-muted">{t.priceNoHistory}</p>

  const locale = lang === "ar" ? "ar" : "en"
  const fmtDate = (ms: number) => new Date(ms).toLocaleDateString(locale, { month: "numeric", day: "numeric" })

  const projColor = forecast?.direction === "up" ? UP
    : forecast?.direction === "down" ? DOWN : FLAT
  // Validated-volatility symbols lead with expected magnitude, not direction — draw
  // the projection band neutral rather than red/green so it reads as a ± range.
  const showVolatility = !!forecast?.volatility_signal_validated && forecast?.predicted_volatility_pct != null
  const bandColor = showVolatility ? FLAT : projColor

  return (
    <div className="w-full">
      <ResponsiveContainer width="100%" height={height}>
        <ComposedChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: 0 }}>
          <CartesianGrid stroke={CHART_GRID} strokeDasharray="3 3" />
          <XAxis
            dataKey="t" type="number" scale="time" domain={["dataMin", "dataMax"]}
            tickFormatter={fmtDate} tick={{ fill: CHART_TICK, fontSize: 10 }} minTickGap={40} stroke={CHART_AXIS}
          />
          <YAxis domain={["auto", "auto"]} tick={{ fill: CHART_TICK, fontSize: 10 }} width={48} stroke={CHART_AXIS} />
          <Tooltip
            contentStyle={{ background: CARD, border: `1px solid ${CHART_TOOLTIP_BORDER}`, color: TEXT_PRIMARY, fontSize: 12 }}
            labelStyle={{ color: CHART_TICK }}
            labelFormatter={(ms) => fmtDate(Number(ms))}
          />
          {forecast?.band_low != null && (
            <Area dataKey="band" stroke="none" fill={bandColor} fillOpacity={0.18} isAnimationActive={false} />
          )}
          <Line type="monotone" dataKey="value" stroke={CHART_SERIES} dot={false} strokeWidth={1.5} isAnimationActive={false} />
          {markers.length > 0 && (
            <Scatter data={markers} dataKey="value" shape={EventMarkerShape} isAnimationActive={false} />
          )}
          <Line
            type="monotone" dataKey="projection" stroke={projColor} strokeDasharray="5 4"
            strokeWidth={1.5} dot={{ r: 2 }} connectNulls isAnimationActive={false}
          />
        </ComposedChart>
      </ResponsiveContainer>
      {forecast && (
        showVolatility ? (
          <p className="mt-1 text-center text-[0.7rem] text-app-text-muted">
            {t.forecastExpectedMove}: ±{forecast.predicted_volatility_pct!.toFixed(2)}% · {forecast.horizon_days}d
          </p>
        ) : (
          <p className="mt-1 text-center text-[0.7rem] text-app-text-muted">
            {t.forecastProjection}:{" "}
            {forecast.direction === "up" ? "▲" : forecast.direction === "down" ? "▼" : "→"}{" "}
            {forecast.predicted_change_pct >= 0 ? "+" : ""}
            {forecast.predicted_change_pct.toFixed(2)}% · {t.forecastProbUp} {(forecast.proba_up * 100).toFixed(0)}%
          </p>
        )
      )}
      {forecast?.rationale && (
        <p className="mt-1 px-1 text-[0.72rem] italic leading-snug text-app-text-muted">
          {forecast.rationale}
        </p>
      )}
    </div>
  )
}
