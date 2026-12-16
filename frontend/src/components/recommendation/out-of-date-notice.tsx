import Link from "next/link";
import { Button } from "@/components/ui/button";
import { navHref } from "@/lib/nav";

interface OutOfDateNoticeProps {
  /** The pipeline is writing the research and report again. */
  running: boolean;
  onRunAgain: () => void;
}

/** The report was written before something it rests on changed. It stays readable; it cannot be signed off. */
export function OutOfDateNotice({ running, onRunAgain }: OutOfDateNoticeProps) {
  return (
    <section aria-label="Report out of date" data-testid="out-of-date" className="space-y-2 rounded-xl border-2 border-gold/60 bg-gold/10 p-4">
      <p className="text-sm font-semibold text-navy">Out of date: something this report rests on changed after it was written.</p>
      <p className="text-sm text-navy">The figures and the waterfall above are worked out from the case as it now stands. The report below was written before that.</p>
      <div className="flex flex-wrap items-center gap-3">
        <Button size="sm" onClick={onRunAgain} disabled={running}>
          {running ? "Running research and report…" : "Run research and report again"}
        </Button>
        <Link href={navHref("loss_mitigation", "pipeline")} className="text-sm font-semibold text-teal underline underline-offset-4">
          See the pipeline
        </Link>
      </div>
    </section>
  );
}
