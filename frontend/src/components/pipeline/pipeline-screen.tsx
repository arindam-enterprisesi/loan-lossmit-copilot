import { notFound } from "next/navigation";
import { PageHeader } from "@/components/layout/page-header";
import { NoCases } from "@/components/shared/no-cases";
import { findNavItem, pillarFromSlug } from "@/lib/nav";
import { loadCases } from "@/lib/server-api";
import { PipelineWorkspace } from "./pipeline-workspace";

/** Server shell for the "Pipeline" menu item. Only the Loss Mitigation pillar has it. */
export async function PipelineScreen({ params }: { params: Promise<{ pillar: string }> }) {
  const { pillar: pillarSlug } = await params;
  const pillar = pillarFromSlug(pillarSlug);
  const item = pillar ? findNavItem(pillar, "pipeline") : undefined;
  if (!pillar || !item) notFound();

  const cases = await loadCases(pillar);
  return (
    <>
      <PageHeader
        title={item.label}
        description="The case from intake to report: what has run, what is out of date and what is waiting on you. It confirms nothing and decides nothing."
      />
      {cases.length === 0 ? <NoCases /> : <PipelineWorkspace cases={cases} pillar={pillar} />}
    </>
  );
}
