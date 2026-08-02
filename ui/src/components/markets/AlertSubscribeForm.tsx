import { useState } from "react"
import { subscribeAlert } from "../../api/alerts"
import { useLanguage } from "../../contexts/LanguageContext"
import { Input } from "@/components/ui/input"
import { Button } from "@/components/ui/button"

interface AlertSubscribeFormProps {
  symbol: string
}

type Status = "idle" | "loading" | "success" | "error"

// Symbol-scoped "email me when this moves" form — bundles the causing event(s) +
// rationale into the alert email (see alerts/tasks.py::check_move_alerts_task).
export default function AlertSubscribeForm({ symbol }: AlertSubscribeFormProps) {
  const { t } = useLanguage()
  const [open, setOpen] = useState(false)
  const [email, setEmail] = useState("")
  const [thresholdPct, setThresholdPct] = useState(3)
  const [status, setStatus] = useState<Status>("idle")
  const [message, setMessage] = useState<string | null>(null)

  function toggle() {
    setOpen((o) => !o)
    setStatus("idle")
    setMessage(null)
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    setStatus("loading")
    try {
      const res = await subscribeAlert(email, symbol, thresholdPct)
      setStatus("success")
      setMessage(res.detail)
    } catch (err) {
      setStatus("error")
      setMessage(err instanceof Error ? err.message : String(err))
    }
  }

  return (
    <div className="relative">
      <button
        onClick={toggle}
        className="shrink-0 rounded border border-app-border px-2 py-1 text-[0.68rem] font-medium text-app-text-muted transition-colors hover:border-app-border-subtle hover:text-app-text-primary"
      >
        {t.alertSubscribeButton}
      </button>
      {open && (
        <>
          <div onClick={() => setOpen(false)} className="fixed inset-0 z-40" />
          <div className="absolute right-0 top-full z-50 mt-1 w-64 rounded-md border border-app-border bg-app-surface p-3 shadow-lg">
            <div className="mb-2 text-[0.72rem] font-bold uppercase tracking-wide text-app-text-heading">
              {t.alertSubscribeTitle} — {symbol}
            </div>
            {status === "success" ? (
              <p className="text-[0.78rem] leading-snug text-app-accent-green">{message}</p>
            ) : (
              <form onSubmit={handleSubmit} className="flex flex-col gap-2">
                <Input
                  type="email"
                  required
                  autoFocus
                  placeholder="your@email.com"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  disabled={status === "loading"}
                  className="border-app-border-subtle bg-app-bg text-[0.8rem] text-app-text-heading"
                />
                <label className="flex items-center gap-2 text-[0.72rem] text-app-text-muted">
                  {t.alertThresholdLabel}
                  <Input
                    type="number"
                    min={0.5}
                    max={20}
                    step={0.5}
                    required
                    value={thresholdPct}
                    onChange={(e) => setThresholdPct(Number(e.target.value))}
                    disabled={status === "loading"}
                    className="h-7 w-16 border-app-border-subtle bg-app-bg text-[0.8rem] text-app-text-heading"
                  />
                  %
                </label>
                <Button
                  type="submit"
                  disabled={status === "loading"}
                  className="w-full border-none bg-app-accent-red text-[0.78rem] font-semibold text-white hover:bg-app-accent-red/90"
                >
                  {status === "loading" ? t.alertSubscribing : t.alertSubscribeButton}
                </Button>
                {status === "error" && message && (
                  <p className="text-[0.7rem] text-app-accent-red">{message}</p>
                )}
              </form>
            )}
          </div>
        </>
      )}
    </div>
  )
}
