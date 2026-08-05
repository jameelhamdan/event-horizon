'use client'

import { useEffect, useMemo, useState } from "react"
import {
  ResponsiveContainer, ComposedChart, Area, Line, Bar, Scatter, XAxis, YAxis, Tooltip, CartesianGrid,
} from "recharts"
import { fetchPriceHistory, fetchPriceBars, fetchForecasts } from "../../api/streams"
import { useLanguage } from "../../contexts/LanguageContext"
import { buildEventMarkers, appendForecastCone } from "../../lib/forecastChart"
import { eventsInWindow } from "../../lib/pressure"
import EventMarkerShape from "./EventMarkerShape"
import WhyMoving from "./WhyMoving"
import AlertSubscribeForm from "./AlertSubscribeForm"
import type { StreamKey, PricePoint, EventSummary, Forecast } from "../../types"
import { CARD, CHART_AXIS, CHART_GRID, CHART_TICK, CHART_TOOLTIP_BORDER, CHART_VOLUME, DOWN, FLAT, TEXT_PRIMARY, UP } from "@/lib/theme"

function fmtValue(v: number, streamKey: StreamKey): string {
  if (streamKey === "forex") return v.toFixed(4)
  if (v >= 1000) return v.toLocaleString("en-US", { maximumFractionDigits: 2 })
  if (v >= 1) return v.toFixed(2)
  return v.toFixed(4)
}

interface SymbolDetailProps {
  symbol: string
  streamKey: StreamKey
  name?: string
  /** Page-level range in calendar days back from today. */
  days: number
  /** Routed events for this symbol — rendered as ▲▼ markers on the price line. */
  events?: EventSummary[]
}

interface ChartPoint {
  t: number
  value?: number
  volume?: number | null
  /** Forecast forward projection — set on the last real point (anchor) and the future point. */
  projection?: number
  band?: [number, number]
}

// Master-detail chart driven by the page range selector. Short ranges (≤7d) use the high-frequency
// intraday PriceTick history; longer ranges use the daily PriceBar substrate (panel symbols). Each
// source falls back to the other when empty, so non-panel symbols still render whatever exists.
export default function SymbolDetail({ symbol, streamKey, name, days, events = [] }: SymbolDetailProps) {
  const { t, lang } = useLanguage()
  const [data, setData] = useState<PricePoint[]>([])
  const [resolvedName, setResolvedName] = useState<string | undefined>(name)
  const [loading, setLoading] = useState(true)
  const [forecasts, setForecasts] = useState<Forecast[]>([])
  const [spikeAt, setSpikeAt] = useState<number | null>(null)

  useEffect(() => { setResolvedName(name) }, [name, symbol])
  useEffect(() => { setSpikeAt(null) }, [symbol])

  // Every horizon the model serves for this symbol (currently 1d + 5d) — drawn as a
  // widening forward-projection cone on the same chart as the price history, so the
  // "why it moved" and "what's next" signals aren't two separate charts.
  useEffect(() => {
    let cancelled = false
    fetchForecasts({ symbol })
      .then((res) => { if (!cancelled) setForecasts(res.results) })
      .catch(() => { if (!cancelled) setForecasts([]) })
    return () => { cancelled = true }
  }, [symbol])
  // Nearest-horizon forecast — still what drives the summary line/rationale below the chart.
  const forecast = useMemo(
    () => [...forecasts].sort((a, b) => a.horizon_days - b.horizon_days)[0] ?? null,
    [forecasts],
  )

  useEffect(() => {
    let cancelled = false
    setLoading(true)

    const fromIntraday = () =>
      fetchPriceHistory(symbol, { hours: days * 24, limit: 5000 }).then((res) => {
        if (res.results[0]?.name) setResolvedName((n) => n ?? res.results[0].name)
        return res.results
          .map((r) => ({ t: new Date(r.occurred_at).getTime(), value: r.value, volume: r.volume }))
      })

    const fromBars = () =>
      fetchPriceBars(symbol, { limit: days + 1 }).then((res) => {
        if (res.results[0]?.name) setResolvedName((n) => n ?? res.results[0].name)
        return res.results
          .map((b) => ({ t: new Date(b.date).getTime(), value: b.close, volume: b.volume }))
      })

    // Short windows favour intraday detail; long windows favour daily bars. Fall back either way.
    const primary = days <= 7 ? fromIntraday : fromBars
    const secondary = days <= 7 ? fromBars : fromIntraday

    primary()
      .then((pts) => (pts.length > 0 ? pts : secondary().catch(() => [])))
      .catch(() => secondary().catch(() => []))
      .then((pts) => {
        if (cancelled) return
        setData([...pts].sort((a, b) => a.t - b.t))
      })
      .finally(() => { if (!cancelled) setLoading(false) })

    return () => { cancelled = true }
  }, [symbol, days])

  const locale = lang === "ar" ? "ar" : "en"
  const fmtTime = (ms: number) => {
    const d = new Date(ms)
    return days <= 7
      ? d.toLocaleString(locale, { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" })
      : d.toLocaleDateString(locale, { year: days >= 365 ? "2-digit" : undefined, month: "numeric", day: "numeric" })
  }

  // Window stats derived from the plotted series.
  const stats = useMemo(() => {
    if (data.length === 0) return null
    const first = data[0].value
    const last = data[data.length - 1].value
    const values = data.map((p) => p.value)
    const high = Math.max(...values)
    const low = Math.min(...values)
    const changePct = first !== 0 ? ((last - first) / first) * 100 : 0
    return { last, high, low, changePct }
  }, [data])

  const up = (stats?.changePct ?? 0) >= 0
  const lineColor = up ? UP : DOWN
  const hasVolume = data.some((p) => p.volume != null && p.volume > 0)
  const gradientId = `grad-${symbol.replace(/[^a-zA-Z0-9]/g, "")}`
  const markers = useMemo(() => buildEventMarkers(events, symbol, data, lang), [events, symbol, data, lang])

  // Real price history plus one forward point per served horizon, each carrying its
  // own projected price + confidence band — `value` is left unset on those points so
  // the solid price line stops at "today" and only the dashed cone continues, widening
  // from a point at "now" to a wider band at each further-out horizon.
  const chartData: ChartPoint[] = useMemo(() => {
    const pts: ChartPoint[] = data.map((p) => ({ t: p.t, value: p.value, volume: p.volume }))
    return appendForecastCone(pts, forecasts)
  }, [data, forecasts])
  const projColor = forecast?.direction === "up" ? UP
    : forecast?.direction === "down" ? DOWN : FLAT

  return (
    <section className="flex min-w-0 flex-col overflow-hidden rounded-lg border border-app-border bg-app-surface">
      <header className="flex flex-wrap items-end justify-between gap-x-4 gap-y-1 border-b border-app-border px-4 py-3">
        <div className="min-w-0">
          <div className="font-mono text-sm font-semibold text-app-text-heading">{symbol}</div>
          {resolvedName && (
            <div className="truncate text-[0.72rem] text-app-text-muted">{resolvedName}</div>
          )}
        </div>
        {stats && (
          <div className="flex items-end gap-4 text-right">
            <div>
              <div className="font-mono text-lg font-semibold tabular-nums text-app-text-primary">
                {fmtValue(stats.last, streamKey)}
              </div>
              <div
                className="font-mono text-[0.78rem] font-medium tabular-nums"
                style={{ color: lineColor }}
              >
                {up ? "+" : ""}{stats.changePct.toFixed(2)}%
              </div>
            </div>
            <dl className="hidden gap-3 text-[0.66rem] text-app-text-muted sm:flex">
              <div>
                <dt className="uppercase tracking-wide">{t.symbolRangeHigh}</dt>
                <dd className="font-mono tabular-nums text-app-text-primary">{fmtValue(stats.high, streamKey)}</dd>
              </div>
              <div>
                <dt className="uppercase tracking-wide">{t.symbolRangeLow}</dt>
                <dd className="font-mono tabular-nums text-app-text-primary">{fmtValue(stats.low, streamKey)}</dd>
              </div>
            </dl>
          </div>
        )}
        <AlertSubscribeForm symbol={symbol} />
      </header>

      <div className="p-3">
        {loading ? (
          <div className="flex h-[340px] items-center justify-center text-xs text-app-text-muted">{t.loading}</div>
        ) : data.length === 0 ? (
          <div className="flex h-[340px] items-center justify-center text-xs text-app-text-muted">{t.priceNoHistory}</div>
        ) : (
          <ResponsiveContainer width="100%" height={340}>
            <ComposedChart
              data={chartData} margin={{ top: 8, right: 8, bottom: 0, left: 8 }} syncId="market-detail" syncMethod="value"
              onClick={(e) => { if (e?.activeLabel != null) setSpikeAt(Number(e.activeLabel)) }}
              style={{ cursor: "pointer" }}
            >
              <defs>
                <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor={lineColor} stopOpacity={0.25} />
                  <stop offset="100%" stopColor={lineColor} stopOpacity={0} />
                </linearGradient>
              </defs>
              <CartesianGrid stroke={CHART_GRID} vertical={false} />
              <XAxis
                dataKey="t" type="number" scale="time" domain={["dataMin", "dataMax"]}
                tickFormatter={fmtTime} tick={{ fontSize: 10, fill: CHART_TICK }} stroke={CHART_AXIS} minTickGap={48}
              />
              <YAxis
                yAxisId="price" orientation="right" domain={["auto", "auto"]} width={56}
                tick={{ fontSize: 10, fill: CHART_TICK }} stroke={CHART_AXIS}
                tickFormatter={(v: number) => fmtValue(v, streamKey)}
              />
              {hasVolume && <YAxis yAxisId="vol" hide domain={[0, (dataMax: number) => dataMax * 4]} />}
              {hasVolume && <Bar yAxisId="vol" dataKey="volume" fill={CHART_VOLUME} isAnimationActive={false} />}
              <Area
                yAxisId="price" type="monotone" dataKey="value" stroke="none"
                fill={`url(#${gradientId})`} isAnimationActive={false}
              />
              <Line
                yAxisId="price" type="monotone" dataKey="value" stroke={lineColor}
                strokeWidth={1.75} dot={false} isAnimationActive={false}
              />
              {markers.length > 0 && (
                <Scatter
                  yAxisId="price" data={markers} dataKey="value"
                  shape={EventMarkerShape} isAnimationActive={false}
                />
              )}
              {forecasts.some((f) => f.band_low != null && f.band_high != null) && (
                <Area
                  yAxisId="price" dataKey="band" stroke="none"
                  fill={projColor} fillOpacity={0.15} isAnimationActive={false}
                />
              )}
              {forecast && (
                <Line
                  yAxisId="price" type="monotone" dataKey="projection" stroke={projColor}
                  strokeWidth={1.75} strokeDasharray="5 4" dot={{ r: 3 }}
                  connectNulls isAnimationActive={false}
                />
              )}
              <Tooltip
                contentStyle={{ background: CARD, border: `1px solid ${CHART_TOOLTIP_BORDER}`, borderRadius: 6, fontSize: "0.72rem" }}
                labelStyle={{ color: CHART_TICK }}
                itemStyle={{ color: TEXT_PRIMARY }}
                labelFormatter={(ms) => fmtTime(Number(ms))}
                formatter={(val, n) =>
                  n === "value"
                    ? [fmtValue(Number(val), streamKey), symbol]
                    : n === "projection"
                      ? [fmtValue(Number(val), streamKey), t.forecastProjection]
                      : [String(val), t.priceVolume]
                }
              />
            </ComposedChart>
          </ResponsiveContainer>
        )}
        {markers.length > 0 && (
          <p className="mt-1 px-1 text-[0.65rem] text-app-text-muted">{t.markerLegend}</p>
        )}
        {forecast && (
          <div className="mt-2 rounded-md border border-app-border bg-app-bg/40 px-2.5 py-2">
            {forecast.volatility_signal_validated && forecast.predicted_volatility_pct != null ? (
              <>
                <p className="text-[0.72rem] font-medium tabular-nums text-app-text-heading">
                  {t.forecastExpectedMove}: ±{forecast.predicted_volatility_pct.toFixed(2)}%{" "}
                  <span className="text-app-text-muted">({forecast.horizon_days}d)</span>
                </p>
                <p className="mt-0.5 text-[0.66rem] tabular-nums text-app-text-muted">
                  {forecast.direction === "up" ? "▲" : forecast.direction === "down" ? "▼" : "→"}{" "}
                  {forecast.predicted_change_pct >= 0 ? "+" : ""}
                  {forecast.predicted_change_pct.toFixed(2)}% · {t.forecastProbUp}{" "}
                  {(forecast.proba_up * 100).toFixed(0)}%
                </p>
              </>
            ) : (
              <p className="text-[0.72rem] font-medium tabular-nums" style={{ color: projColor }}>
                {forecast.direction === "up" ? "▲" : forecast.direction === "down" ? "▼" : "→"}{" "}
                {forecast.predicted_change_pct >= 0 ? "+" : ""}
                {forecast.predicted_change_pct.toFixed(2)}%{" "}
                <span className="text-app-text-muted">
                  ({t.forecastProbUp} {(forecast.proba_up * 100).toFixed(0)}%, {forecast.horizon_days}d)
                </span>
              </p>
            )}
            {forecast.rationale && (
              <p className="mt-1 text-[0.72rem] italic leading-snug text-app-text-muted">
                {forecast.rationale}
              </p>
            )}
          </div>
        )}
        {spikeAt != null && (
          <div className="mt-2 rounded-md border border-app-border bg-app-bg/40 p-2.5">
            <div className="mb-2 flex items-center justify-between">
              <span className="text-[0.7rem] font-semibold uppercase tracking-wide text-app-text-muted">
                {t.spikeExplainTitle}
              </span>
              <button
                onClick={() => setSpikeAt(null)}
                className="rounded px-1.5 py-0.5 text-[0.68rem] text-app-text-muted hover:text-app-text-primary"
              >
                {t.spikeExplainClose}
              </button>
            </div>
            <WhyMoving
              symbol={symbol}
              events={eventsInWindow(events, spikeAt, 48)}
              loading={false}
              asOf={spikeAt}
            />
          </div>
        )}
        {markers.length === 0 && spikeAt == null && data.length > 0 && (
          <p className="mt-1 px-1 text-[0.65rem] text-app-text-muted">{t.spikeExplainHint}</p>
        )}
      </div>
    </section>
  )
}
