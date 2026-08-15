"use client";

import { useLanguage } from "../../contexts/LanguageContext";
import TokenActionPage from "./TokenActionPage";

export default function AlertUnsubscribePage() {
  const { t } = useLanguage();
  return (
    <TokenActionPage
      endpoint="/api/alerts/unsubscribe"
      title={t.alertUnsubscribeTitle}
      pendingText={t.alertUnsubscribing}
      successHeading={t.alertUnsubscribed}
      errorHeading={t.alertUnsubscribeFailed}
      successGlyph="✓"
    />
  );
}
