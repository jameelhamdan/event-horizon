import constants from "@/constants"

const BASE = constants.API_BASE

export async function subscribeAlert(email: string, symbol: string, thresholdPct: number): Promise<{ detail: string }> {
  const res = await fetch(`${BASE}/alerts/subscribe/`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, symbol, threshold_pct: thresholdPct }),
  })
  const data = await res.json()
  if (!res.ok) throw new Error(data?.detail ?? `API error ${res.status}`)
  return data
}
