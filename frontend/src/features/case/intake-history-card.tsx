import type { ReactNode } from "react";
import type { IntakeCompletion, Summary } from "@/lib/api";
import { Badge, Icons, type Tone } from "@/components/ui";
import { cn } from "@/lib/utils";

const VERDICT: Record<NonNullable<IntakeCompletion["assessment"]>["verdict"], { label: string; tone: Tone }> = {
  enough: { label: "AI check: history enough", tone: "success" },
  limited: { label: "AI check: history limited", tone: "warning" },
  insufficient: { label: "AI check: history insufficient", tone: "danger" },
  unavailable: { label: "AI check: not available", tone: "neutral" },
};

/** How the intake history was taken (backend services/intake_completion), so the doctor knows how
 * complete it is before reading the differential: what ended it, how many questions, and - when the
 * patient stopped early - the AI's check, the warning the patient saw and what is still to ask. */
export function IntakeHistoryCard({ summary }: { summary: Summary | null | undefined }) {
  const c = summary?.sections as IntakeCompletion | undefined;
  if (!c) return null;
  const counts = `${c.questions_asked} question${c.questions_asked === 1 ? "" : "s"} asked, ${c.focused_questions} of up to ${c.max_focused_questions} follow-up`;

  if (c.ended_by !== "patient_stopped") {
    return (
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-md border border-line px-3.5 py-2.5 text-sm">
        <Icons.list size={15} className="shrink-0 text-fg-muted" aria-hidden="true" />
        <span className="font-medium">How the history was taken:</span>
        <span className="text-fg-muted">{c.label} ({counts}).</span>
      </div>
    );
  }

  const a = c.assessment;
  const verdict = VERDICT[a?.verdict ?? "unavailable"];
  const concerning = a?.verdict === "limited" || a?.verdict === "insufficient";
  return (
    <section className={cn("space-y-3 rounded-lg border p-4 text-sm", concerning ? "border-warning bg-warning-soft/40" : "border-line")}
      aria-labelledby="intake-history-title">
      <div className="flex flex-wrap items-center gap-2">
        <Icons.alert size={16} className={cn("shrink-0", concerning ? "text-warning" : "text-fg-muted")} aria-hidden="true" />
        <h3 id="intake-history-title" className="min-w-0 flex-1 font-semibold">The patient stopped the intake questions early</h3>
        <Badge tone={verdict.tone}>{verdict.label}</Badge>
      </div>
      <p className="text-fg-muted">
        After {counts}. The option to stop appears after {c.stop_offer_after} questions.
      </p>

      <Row label="What happened">
        {c.bypassed
          ? a?.verdict === "unavailable"
            ? "The AI could not check the history, so the patient was asked to confirm, and chose to stop and continue to booking."
            : "The patient was warned that the doctor may need more information, and chose to stop anyway and continue to booking."
          : "The AI judged the history enough, so intake closed without a warning."}
      </Row>
      {a?.rationale ? <Row label="AI reasoning">{a.rationale}</Row> : null}

      {a?.red_flags_unscreened ? (
        <p className="flex items-start gap-2 rounded-md bg-danger-soft px-3 py-2 font-medium text-danger">
          <Icons.alert size={15} className="mt-0.5 shrink-0" aria-hidden="true" />
          Warning signs for this complaint were not screened during intake. Screen for them at the consultation.
        </p>
      ) : null}

      {a?.missing_for_doctor.length ? (
        <Row label="Not yet asked: cover at the consultation">
          <ul className="mt-0.5 list-disc space-y-0.5 pl-5">{a.missing_for_doctor.map((t) => <li key={t}>{t}</li>)}</ul>
        </Row>
      ) : null}

      {c.warned && a?.missing_for_patient.length ? (
        <p className="border-t border-line pt-2.5 text-xs text-fg-subtle">
          The patient was shown: &ldquo;They would still like to know: {a.missing_for_patient.join("; ")}.&rdquo;
        </p>
      ) : null}
      <p className="text-xs text-fg-subtle">
        AI decision support about intake completeness. It never changes the priority or the routing.
      </p>
    </section>
  );
}

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <p className="text-xs font-medium text-fg-muted">{label}</p>
      <div className="mt-0.5 text-fg">{children}</div>
    </div>
  );
}
