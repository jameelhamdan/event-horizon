'use client'

import { useEffect, useMemo, useState } from "react"
import {
  LineChart, Line, XAxis, YAxis, Tooltip, ResponsiveContainer, CartesianGrid, Legend,
} from "recharts"
import { fetchPriceBars } from "../../api/streams"
import { useLanguage } from "../../contexts/LanguageContext"
import { SERIES as SERIES_COLORS } from "@/lib/theme"
import { CARD, CHART_AXIS, CHART_GRID, CHART_TICK, CHART_TOOLTIP_BORDER, TEXT_PRIMARY } from "@/lib/theme"

// A small, representative slice of the forecast panel symbols. Overlaying every symbol would be
// unreadable, so we pick cross-asset bellwethers (metal / energy / dollar / equity / crypto / vol).
// The one place near-monochrome doesn't apply: six overlaid series can't be told
// apart by shape. Low-chroma palette, with dash patterns as a second channel so
// the chart is still readable without relying on colour alone.
const SERIES: { symbol: string; label: string; color: string; dash?: string }[] = [
  { symbol: "GC=F", label: "Gold", color: SERIES_COLORS.gold },
  { symbol: "CL=F", label: "Oil", color: SERIES_COLORS.oil, dash: "5 3" },
  { symbol: "DX-Y.NYB", label: "USD", color: SERIES_COLORS.usd },
  { symbol: "SPY", label: "SPY", color: SERIES_COLORS.spy, dash: "5 3" },
  { symbol: "BTC-USD", label: "BTC", color: SERIES_COLORS.btc },
  { symbol: "^VIX", label: "VIX", color: SERIES_COLORS.vix, dash: "2 3" },
]

interface Row {
  date: string
  [symbol: string]: number | string | undefined
}

interface IndicatorsLineChartProps {
  days?: number
  height?: number
}

// Multi-indicator overlay: each indicator's daily close is rebased to 0% at the window start so
// they share one axis and you can read how they move *relative to each other* (cause/effect over
// time). Data comes from the same daily PriceBar substrate the forecast charts use.
export default function IndicatorsLineChart({ days = 90, height = 260 }: IndicatorsLineChartProps) {
  const { t } = useLanguage()
  const [series, setSeries] = useState<Record<string, { date: string; close: number }[]>>({})
  const [loading, setLoading] = useState(true)

  // Daily bars: cap the number fetched to the calendar window (weekends/holidays mean we get fewer
  // back). +1 so a 1-day range still returns the most recent bar.
  const limit = Math.max(days + 1, 2)

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    Promise.all(
      SERIES.map((s) =>
        fetchPriceBars(s.symbol, { limit })
          .then((r) => [s.symbol, r.results.map((b) => ({ date: b.date.slice(0, 10), close: b.close }))] as const)
          .catch(() => [s.symbol, [] as { date: string; close: number }[]] as const),
      ),
    )
      .then((entries) => { if (!cancelled) setSeries(Object.fromEntries(entries)) })
      .finally(() => { if (!cancelled) setLoading(false) })
    return () => { cancelled = true }
  }, [limit])

  // Merge all series into one date-keyed table, rebasing each to % change from its first close.
  const { data, present } = useMemo(() => {
    const byDate = new Map<string, Row>()
    const present: typeof SERIES = []
    for (const s of SERIES) {
      const bars = series[s.symbol] ?? []
      if (bars.length === 0) continue
      present.push(s)
      const base = bars[0].close
      if (!base) continue
      for (const b of bars) {
        const row = byDate.get(b.date) ?? { date: b.date }
        row[s.symbol] = ((b.close - base) / base) * 100
        byDate.set(b.date, row)
      }
    }
    const data = [...byDate.values()].sort((a, b) => a.date.localeCompare(b.date))
    return { data, present }
  }, [series])

  if (loading) return <p className="py-6 text-center text-xs text-app-text-muted">…</p>
  if (data.length === 0)
    return <p className="py-6 text-center text-xs text-app-text-muted">{t.priceNoHistory}</p>

  return (
    <div className="w-full">
      <ResponsiveContainer width="100%" height={height}>
        <LineChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: 0 }}>
          <CartesianGrid stroke={CHART_GRID} strokeDasharray="3 3" />
          <XAxis dataKey="date" tick={{ fill: CHART_TICK, fontSize: 10 }} minTickGap={40} stroke={CHART_AXIS} />
          <YAxis
            tick={{ fill: CHART_TICK, fontSize: 10 }} width={44} stroke={CHART_AXIS}
            tickFormatter={(v: number) => `${v >= 0 ? "+" : ""}${v.toFixed(0)}%`}
          />
          <Tooltip
            contentStyle={{ background: CARD, border: `1px solid ${CHART_TOOLTIP_BORDER}`, color: TEXT_PRIMARY, fontSize: 12 }}
            labelStyle={{ color: CHART_TICK }}
            formatter={(v, name) => {
              const n = typeof v === "number" ? v : Number(v)
              return [`${n >= 0 ? "+" : ""}${n.toFixed(2)}%`, name]
            }}
          />
          <Legend wrapperStyle={{ fontSize: 11, color: CHART_TICK }} />
          {present.map((s) => (
            <Line
              key={s.symbol} type="monotone" dataKey={s.symbol} name={s.label}
              stroke={s.color} strokeDasharray={s.dash} dot={false} strokeWidth={1.5}
              connectNulls isAnimationActive={false}
            />
          ))}
        </LineChart>
      </ResponsiveContainer>
      <p className="mt-1 text-[0.65rem] text-app-text-muted">{t.indicatorsCompareNote}</p>
    </div>
  )
}
