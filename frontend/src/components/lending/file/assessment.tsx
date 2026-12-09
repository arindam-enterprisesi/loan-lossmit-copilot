import { formatMoney, humanize } from "@/lib/format";
import type { Assessment, Figure, Passage, RuleResult } from "@/lib/lending";
import { Pill, Section } from "../parts";

export const RULE_LABEL: Record<RuleResult["status"], [string, string]> = {
  within: ["Within policy", "good"],
  review: ["For review", "watch"],
  exception: ["Needs an exception", "watch"],
  outside: ["Outside policy", "bad"],
  prohibited: ["Prohibited by policy", "bad"],
  cannot_check: ["Cannot check", "plain"],
};

/** Shows a figure as the server computed it. A ratio arrives as a fraction and is moved to percent
 * by shifting the decimal point in the text, so nothing is recalculated here. */
export function figureText(figure: Figure): string {
  if (figure.unit === "bbd") return formatMoney(figure.value);
  if (figure.unit === "percent") return `${figure.value}%`;
  if (figure.unit === "ratio") {
    const [whole, fraction = ""] = figure.value.split(".");
    const digits = `${fraction}00`;
    const percent = `${whole}${digits.slice(0, 2)}`.replace(/^0+(?=\d)/, "");
    return `${percent}.${(digits.slice(2) + "00").slice(0, 2)}%`;
  }
  return figure.value;
}

/** A rule's clause, opening to the text behind it. Policy words are marked as a quote: they are
 * the document's, not the system's. */
function ClauseText({ clause, passages }: { clause: string; passages?: Passage[] }) {
  if (!passages?.length) return <>{clause}</>;
  return (
    <details>
      <summary className="cursor-pointer underline">{clause}</summary>
      {passages.map((p) => (
        <figure key={p.ref} className="mt-2 max-w-md">
          <figcaption className="font-medium">
            {p.quoted ? "Quoted from the " : ""}
            {p.source}: {p.heading}
          </figcaption>
          {p.quoted ? (
            <blockquote className="mt-1 space-y-1 border-l-2 pl-2">
              {p.lines.map((line) => (
                <p key={line}>{line}</p>
              ))}
            </blockquote>
          ) : (
            <ul className="mt-1 space-y-1">
              {p.lines.map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>
          )}
          {p.withheld ? (
            <p className="mt-1 italic">
              {p.withheld} line(s) not shown because of their wording. Read {p.ref} in the policy document.
            </p>
          ) : null}
        </figure>
      ))}
    </details>
  );
}

export function Rules({ rules }: { rules: RuleResult[] }) {
  return (
    <table className="w-full text-sm">
      <thead>
        <tr className="border-b text-left text-xs text-muted-foreground">
          <th className="py-1">Rule</th>
          <th>Result</th>
          <th>Detail</th>
          <th>Policy clause</th>
        </tr>
      </thead>
      <tbody>
        {rules.map((r) => (
          <tr key={r.rule_id} className="border-b align-top last:border-0">
            <td className="py-1.5 pr-2">
              {r.title}
              <div className="font-mono text-[11px] text-muted-foreground">{r.rule_id}</div>
            </td>
            <td className="pr-2">
              <Pill tone={RULE_LABEL[r.status][1]}>{RULE_LABEL[r.status][0]}</Pill>
            </td>
            <td className="pr-2">{r.detail}</td>
            <td className="text-xs text-muted-foreground">
              <ClauseText clause={r.clause} passages={r.passages} />
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function AssessmentSection({ assessment }: { assessment: Assessment }) {
  return (
    <>
      <Section
        title="Affordability"
        note={`Computed by code. Policy pack ${assessment.pack_version} (${assessment.label}).${assessment.grade ? ` Risk grade: ${assessment.grade}.` : ""}`}
      >
        {assessment.documents_pending ? <p className="text-sm">{assessment.documents_pending} file(s) still being read.</p> : null}
        {assessment.checks_failed ? <p className="text-sm text-danger">A file could not be read. Check the documents.</p> : null}
        <table className="w-full text-sm">
          <tbody>
            {assessment.figures.map((f) => (
              <tr key={f.name} className="border-b align-top last:border-0">
                <td className="py-1 pr-3">{humanize(f.name)}</td>
                <td className="pr-3 text-right font-semibold whitespace-nowrap">{figureText(f)}</td>
                <td className="text-xs text-muted-foreground">{f.working}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Section>
      <Section title="Declared against documented">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b text-left text-xs text-muted-foreground">
              <th className="py-1">Item</th>
              <th>Declared</th>
              <th>Documented</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {assessment.comparisons.map((c) => (
              <tr key={c.key} className="border-b last:border-0">
                <td className="py-1">{c.label}</td>
                <td>{c.declared ?? "—"}</td>
                <td>{c.documented ?? "—"}</td>
                <td>
                  <Pill tone={c.status === "matches" ? "good" : c.status === "differs" ? "watch" : "plain"}>{humanize(c.status)}</Pill>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Section>
      <Section title="Policy checks">
        <Rules rules={assessment.rules} />
      </Section>
    </>
  );
}
