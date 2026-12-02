"use client";

import { Alert, Button, Icons } from "@/components/ui";
import type { StopQuestionsResponse } from "@/lib/api";

/** Offered once enough questions have been asked (backend `INTAKE_STOP_OFFER_AFTER`), during the
 * focused history only. Stopping asks the AI whether the doctor has enough; if not, the warning
 * below lets the patient keep answering or go on anyway - it never blocks. All wording here is
 * code-written; only the plain-language topics come from the AI. */
export function StopQuestions({ warning, busy, disabled, onStop, onConfirm, onKeepAnswering }: {
  warning: StopQuestionsResponse | null;
  busy: boolean;
  disabled?: boolean;
  onStop: () => void;
  onConfirm: () => void;
  onKeepAnswering: () => void;
}) {
  if (warning) {
    const unchecked = warning.assessment === "unavailable";
    return (
      <Alert tone="warning" title={unchecked ? "Stop the questions now?" : "Your doctor may need a little more information"}>
        <div className="space-y-2.5 text-fg">
          <p>
            {unchecked
              ? "We couldn't check your answers just now. You can stop here and your doctor will ask anything else at your visit."
              : "From what you've told us so far, your doctor may not have enough to go on yet. A few more answers now can make your visit quicker."}
          </p>
          {warning.missing_topics.length ? (
            <div>
              <p className="text-xs font-medium text-fg-muted">They would still like to know:</p>
              <ul className="mt-1 list-disc space-y-0.5 pl-5">
                {warning.missing_topics.map((t) => <li key={t}>{t}</li>)}
              </ul>
            </div>
          ) : null}
          {warning.red_flags_unscreened && warning.emergency_number ? (
            <p className="font-medium text-danger">
              If your symptoms get severe before your visit, call {warning.emergency_number} straight away.
            </p>
          ) : null}
          <div className="flex flex-wrap gap-2 pt-1">
            <Button type="button" size="sm" onClick={onKeepAnswering} disabled={busy}>Keep answering</Button>
            <Button type="button" size="sm" variant="secondary" loading={busy} disabled={disabled} onClick={onConfirm}>
              {unchecked ? "Stop and continue to booking" : "Stop anyway and continue to booking"}
            </Button>
          </div>
        </div>
      </Alert>
    );
  }

  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg border border-line bg-sunken px-3.5 py-2.5">
      <Icons.info size={16} className="shrink-0 text-fg-muted" aria-hidden="true" />
      <p className="min-w-0 flex-1 text-xs leading-5 text-fg-muted">
        You can stop the questions here and go straight to booking. Your doctor will ask anything else at your visit.
      </p>
      <Button type="button" size="sm" variant="secondary" loading={busy} disabled={disabled} onClick={onStop}>
        Stop questions
      </Button>
    </div>
  );
}
