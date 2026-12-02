import { FlagChip } from "@/components/shared/flag-chip";
import { ShowWorkingDrawer } from "@/components/shared/show-working-drawer";
import { creditFigureText, methodLabel } from "@/lib/credit";
import type { CreditAnalysis, CreditFigure } from "@/lib/credit-types";
import { workingEvidence } from "@/lib/income";
import { LineLink } from "./line-link";

interface CreditFiguresProps {
  analysis: CreditAnalysis;
  pillarSlug: string;
}

function Working({ title, figure, analysis, pillarSlug }: { title: string; figure: CreditFigure; analysis: CreditAnalysis; pillarSlug: string }) {
  return (
    <ShowWorkingDrawer
      title={title}
      steps={figure.working}
      evidence={workingEvidence(figure.evidence, pillarSlug, analysis.case_id)}
      triggerAriaLabel={`Show working for ${title}`}
    />
  );
}

/**
 * The headline figures: every bureau score and the representative one with its method, the total revolving
 * utilization, and the monthly payments by account type. Every figure is shown exactly as the backend
 * returned it, with its working. A person decides what any of it means.
 */
export function CreditFigures({ analysis, pillarSlug }: CreditFiguresProps) {
  const { representative, total_revolving_utilization: total } = analysis;
  return (
    <div className="space-y-4">
      <section aria-label="Scores" className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <div className="flex flex-col rounded-xl border bg-panel p-5" data-testid="figure-representative">
          <div className="text-sm font-semibold text-navy">Representative score</div>
          <div className="mt-1 font-heading text-3xl font-bold text-teal">{creditFigureText(representative?.figure)}</div>
          <div className="mt-0.5 text-xs text-muted-foreground">
            {representative
              ? `${methodLabel(representative.method)}${representative.bureau ? ` · ${representative.bureau}` : ""}`
              : "Cannot be worked out yet. See the flags below."}
          </div>
          {representative ? (
            <div className="mt-3">
              <Working title="Representative score" figure={representative.figure} analysis={analysis} pillarSlug={pillarSlug} />
            </div>
          ) : null}
        </div>

        {analysis.scores.map((s) => (
          <div key={s.bureau} className="flex flex-col rounded-xl border bg-card p-5" data-testid={`score-${s.bureau}`}>
            <div className="flex items-center justify-between gap-2 text-sm font-semibold text-navy">
              <span>{s.bureau}</span>
              {s.is_representative ? <FlagChip tone="info">Representative</FlagChip> : null}
            </div>
            <div className="mt-1 font-heading text-3xl font-bold text-navy">{s.score}</div>
            <div className="mt-0.5 text-xs text-muted-foreground">
              Report <LineLink documentId={analysis.document_id} caseId={analysis.case_id} pillarSlug={pillarSlug} lineIds={s.line_ids} />
            </div>
          </div>
        ))}
      </section>

      <section aria-label="Totals" className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <div className="flex flex-col rounded-xl border bg-panel p-5" data-testid="figure-total_utilization">
          <div className="text-sm font-semibold text-navy">Total revolving utilization</div>
          <div className="mt-1 font-heading text-3xl font-bold text-teal">{creditFigureText(total)}</div>
          <div className="mt-0.5 text-xs text-muted-foreground">
            {total ? "All revolving balances against all revolving limits." : "No revolving account with a limit was found."}
          </div>
          {total ? (
            <div className="mt-3">
              <Working title="Total revolving utilization" figure={total} analysis={analysis} pillarSlug={pillarSlug} />
            </div>
          ) : null}
        </div>

        <div className="rounded-xl border bg-card px-5 py-4" data-testid="payments">
          <h3 className="text-sm text-navy">Monthly payments</h3>
          {analysis.payments.length === 0 ? (
            <p className="mt-2 text-sm text-muted-foreground">No monthly payment was found on any account.</p>
          ) : (
            <ul className="mt-2 divide-y">
              {analysis.payments.map((p) => (
                <li key={p.id} className="flex flex-wrap items-center justify-between gap-3 py-2" data-testid={`payment-${p.id}`}>
                  <span className="text-sm font-semibold text-navy">{p.label}</span>
                  <span className="flex items-center gap-3">
                    <span className="font-heading text-lg font-bold text-teal">{creditFigureText(p.figure)}</span>
                    <Working title={`Monthly payments: ${p.label}`} figure={p.figure} analysis={analysis} pillarSlug={pillarSlug} />
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </section>
    </div>
  );
}
