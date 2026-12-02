import { notFound } from "next/navigation";
import { PageHeader } from "@/components/layout/page-header";
import { NoCases } from "@/components/shared/no-cases";
import { findNavItem, pillarFromSlug } from "@/lib/nav";
import { loadCases } from "@/lib/server-api";
import { CreditWorkspace } from "./credit-workspace";

/** Server shell for the "Credit report" menu item. Only the Loan Processing pillar has it. */
export async function CreditScreen({ params }: { params: Promise<{ pillar: string }> }) {
  const { pillar: pillarSlug } = await params;
  const pillar = pillarFromSlug(pillarSlug);
  const item = pillar ? findNavItem(pillar, "credit-report") : undefined;
  if (!pillar || !item) notFound();

  const cases = await loadCases(pillar);
  return (
    <>
      <PageHeader
        title={item.label}
        description="Scores, accounts, late payments and inquiries from the credit report, with the working behind each figure. The report is a simulated sample. A person decides what any of it means."
      />
      {cases.length === 0 ? <NoCases /> : <CreditWorkspace cases={cases} pillarSlug={pillarSlug} />}
    </>
  );
}
