"use client";

import { useState, useEffect, useMemo } from "react";
import { useDocumentTitle } from "../../hooks/useDocumentTitle";
import { useLanguage } from "../../contexts/LanguageContext";

type Status = "loading" | "success" | "error";

interface TokenActionPageProps {
  /** API path prefix the token is appended to, e.g. "/api/alerts/confirm". */
  endpoint: string;
  title: string;
  pendingText: string;
  successHeading: string;
  errorHeading: string;
  successGlyph?: string;
}

/**
 * Landing page for a tokenised email link (confirm / unsubscribe): pull the
 * token off the URL, hit the matching API endpoint once, and render the
 * result. Shared by both alert pages so the two flows can't drift apart.
 */
export default function TokenActionPage({
  endpoint,
  title,
  pendingText,
  successHeading,
  errorHeading,
  successGlyph = "✓",
}: TokenActionPageProps) {
  const { t } = useLanguage();
  useDocumentTitle(title);

  const token = useMemo(
    () => window.location.pathname.split("/").filter(Boolean).pop(),
    [],
  );
  // A missing token is knowable at first render, so seed the error state here
  // rather than setting it from inside the effect (which would cascade renders).
  const [{ status, message }, setResult] = useState<{ status: Status; message: string }>(
    () => (token ? { status: "loading", message: "" } : { status: "error", message: t.invalidLink }),
  );

  useEffect(() => {
    if (!token) return;
    let cancelled = false;
    fetch(`${endpoint}/${token}/`)
      .then(async (res) => {
        const data = await res.json();
        if (cancelled) return;
        setResult({
          status: res.ok ? "success" : "error",
          message: data.detail ?? (res.ok ? "" : t.invalidLink),
        });
      })
      .catch(() => {
        if (cancelled) return;
        setResult({ status: "error", message: t.somethingWentWrong });
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [endpoint, token]);

  return (
    <div className="min-h-screen bg-app-bg text-app-text-primary">
      <nav className="simple-page-nav">
        <a href="/" className="text-[0.82rem] font-medium text-app-text-muted no-underline">
          {t.backToLiveMap}
        </a>
      </nav>

      <div className="simple-page-content">
        {status === "loading" && (
          <p className="text-[0.95rem] text-app-text-muted">{pendingText}</p>
        )}
        {status !== "loading" && (
          <>
            <div
              className={
                status === "success"
                  ? "mb-5 text-[2.5rem] leading-none"
                  : "mb-5 text-[2rem] leading-none text-app-down"
              }
            >
              {status === "success" ? successGlyph : "✕"}
            </div>
            <h1 className="mb-3 text-[1.4rem] font-bold tracking-[-0.01em] text-app-text-heading">
              {status === "success" ? successHeading : errorHeading}
            </h1>
            <p className="mb-8 text-[0.92rem] leading-[1.65] text-app-text-secondary">
              {message}
            </p>
            <a
              href="/markets"
              className={status === "success" ? "simple-page-link-primary" : "simple-page-link-default"}
            >
              {t.goToMarkets}
            </a>
          </>
        )}
      </div>
    </div>
  );
}
