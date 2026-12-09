import { notFound } from "next/navigation";
import { PageHeader } from "@/components/layout/page-header";
import { NoCases } from "@/components/shared/no-cases";
import { findNavItem, pillarFromSlug } from "@/lib/nav";
import { loadCases } from "@/lib/server-api";
import { CommunicationsWorkspace } from "./communications-workspace";

/** Server shell for the "Communications" menu item. Only the Loss Mitigation pillar has it. */
export async function CommunicationsScreen({ params }: { params: Promise<{ pillar: string }> }) {
  const { pillar: pillarSlug } = await params;
  const pillar = pillarFromSlug(pillarSlug);
  const item = pillar ? findNavItem(pillar, "communications") : undefined;
  if (!pillar || !item) notFound();

  const cases = await loadCases(pillar);
  return (
    <>
      <PageHeader
        title={item.label}
        description="The case summary and the letters to the borrower: drafted from stored results, checked, reviewed by you and sent outside the system."
      />
      {cases.length === 0 ? <NoCases /> : <CommunicationsWorkspace cases={cases} />}
    </>
  );
}
