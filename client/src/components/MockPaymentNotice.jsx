import React from 'react';
import { useTranslation } from 'react-i18next';
import { Info } from 'lucide-react';

/**
 * Shown above the enroll/pay button while payments go to the pay-sandbox MoMo simulator
 * (UseMockPayment=true in backend/ecs-template.yaml, and the local docker-compose setup).
 * Build with VITE_MOCK_PAYMENT=false once real MoMo is used to hide it.
 * Hidden for free courses (price 0), since those never reach a payment page.
 */
export default function MockPaymentNotice({ price }) {
  const { t } = useTranslation();
  const env = (typeof import.meta !== 'undefined' && import.meta.env) || {};
  if (env.VITE_MOCK_PAYMENT === 'false' || price === 0) return null;

  return (
    <div className="flex items-start gap-2 rounded-xl border border-sky-200 dark:border-sky-800 bg-sky-50 dark:bg-sky-950/40 px-3 py-2 text-xs leading-relaxed text-sky-800 dark:text-sky-200 text-left">
      <Info className="h-4 w-4 shrink-0 mt-0.5 text-sky-500" />
      <span>{t('payment.mock_notice')}</span>
    </div>
  );
}
