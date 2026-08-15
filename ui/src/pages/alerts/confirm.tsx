"use client";

import { useLanguage } from "../../contexts/LanguageContext";
import TokenActionPage from "./TokenActionPage";

export default function AlertConfirmPage() {
  const { t } = useLanguage();
  return (
    <TokenActionPage
      endpoint="/api/alerts/confirm"
      title={t.alertConfirmTitle}
      pendingText={t.alertConfirming}
      successHeading={t.alertConfirmed}
      errorHeading={t.alertConfirmFailed}
    />
  );
}
