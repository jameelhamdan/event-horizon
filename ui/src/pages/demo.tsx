"use client";

import { Link } from "react-router-dom";
import { SiteHeader } from "../components/layout";
import SymbolDetail from "../components/markets/SymbolDetail";
import WhyMoving from "../components/markets/WhyMoving";
import PressureGauge from "../components/markets/PressureGauge";
import { usePanelEvents, useSymbolEvents } from "../hooks/useMarketEvents";
import { useLanguage } from "../contexts/LanguageContext";
import { useDocumentTitle } from "../hooks/useDocumentTitle";

const DEMO_SYMBOL = "GC=F";
const DEMO_STREAM_KEY = "commodity" as const;
const DEMO_DAYS = 30;

function Section({
  step,
  title,
  body,
  children,
}: {
  step: number;
  title: string;
  body: string;
  children: React.ReactNode;
}) {
  return (
    <section className="flex flex-col gap-3">
      <div className="flex items-start gap-3">
        <span className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-app-accent-red/15 text-[0.72rem] font-bold text-app-accent-red">
          {step}
        </span>
        <div>
          <h2 className="text-base font-semibold text-app-text-heading">{title}</h2>
          <p className="mt-1 max-w-2xl text-[0.82rem] leading-relaxed text-app-text-muted">{body}</p>
        </div>
      </div>
      {children}
    </section>
  );
}

// A narrated, live tour of the core "why did the market move?" loop — reuses the
// exact same components/data the Markets page uses, just walked through in order
// with explanatory captions, so a visitor (or evaluator) can see the whole idea
// work end to end without hunting through the full dashboard.
export default function DemoPage() {
  const { t } = useLanguage();
  useDocumentTitle(t.navDemo);

  const panelEvents = usePanelEvents(DEMO_DAYS);
  const symbolEvents = useSymbolEvents(DEMO_SYMBOL, DEMO_DAYS);

  return (
    <div className="flex min-h-screen flex-col bg-app-bg text-app-text-primary">
      <SiteHeader activePage="demo" />

      <main className="mx-auto flex w-full max-w-4xl flex-1 flex-col gap-10 px-4 py-10 lg:px-0">
        <header className="text-center">
          <div className="mb-4 inline-block rounded-full border border-app-accent-red/20 bg-app-accent-red/10 px-3 py-1 text-xs font-semibold uppercase tracking-wider text-app-accent-red">
            {t.navDemo}
          </div>
          <h1 className="mb-3 text-2xl font-bold tracking-tight text-app-text-heading md:text-3xl">
            {t.demoHeroTitle}
          </h1>
          <p className="mx-auto max-w-xl text-sm leading-relaxed text-app-text-muted">
            {t.demoHeroTagline}
          </p>
        </header>

        <Section step={1} title={t.demoSection1Title} body={t.demoSection1Body}>
          <SymbolDetail
            symbol={DEMO_SYMBOL}
            streamKey={DEMO_STREAM_KEY}
            name="Gold"
            days={DEMO_DAYS}
            events={symbolEvents.events}
          />
        </Section>

        <Section step={2} title={t.demoSection2Title} body={t.demoSection2Body}>
          <div className="rounded-lg border border-app-border bg-app-surface p-4">
            <div className="mb-3 flex items-center justify-between">
              <span className="text-[0.75rem] font-semibold text-app-text-heading">{t.whyMovingTitle}</span>
              <PressureGauge events={panelEvents.events} />
            </div>
            <WhyMoving symbol={DEMO_SYMBOL} events={symbolEvents.events} loading={symbolEvents.loading} />
          </div>
        </Section>

        <Section step={3} title={t.demoSection3Title} body={t.demoSection3Body}>
          <Link
            to="/newsletter"
            className="inline-block w-fit rounded-md border border-app-border bg-app-surface px-4 py-2 text-[0.8rem] font-semibold text-app-text-primary no-underline transition-colors hover:border-app-border-subtle"
          >
            {t.demoCtaNewsletter}
          </Link>
        </Section>

        <Section step={4} title={t.demoSection4Title} body={t.demoSection4Body}>
          <p className="text-[0.78rem] text-app-text-muted">
            ↑ {t.alertSubscribeButton} — {DEMO_SYMBOL}
          </p>
        </Section>

        <div className="flex flex-wrap items-center justify-center gap-3 border-t border-app-border pt-8">
          <Link
            to="/"
            className="rounded-md bg-app-accent-red px-4 py-2 text-[0.82rem] font-semibold text-white no-underline transition-colors hover:bg-app-accent-red/90"
          >
            {t.demoCtaMap}
          </Link>
          <Link
            to="/markets"
            className="rounded-md border border-app-border bg-app-surface px-4 py-2 text-[0.82rem] font-semibold text-app-text-primary no-underline transition-colors hover:border-app-border-subtle"
          >
            {t.demoCtaMarkets}
          </Link>
        </div>
      </main>
    </div>
  );
}
