import { notFound } from "next/navigation";
import { PageHeader } from "@/components/layout/page-header";
import { PB_NAV, type CaseView } from "@/components/lending/pb-nav";
import { PersonalBankingViewScreen } from "@/components/lending/pb-view-screen";

export default async function Page({ params }: { params: Promise<{ view: string }> }) {
  const { view } = await params;
  const item = PB_NAV.find((n) => n.slug === view);
  if (!item) notFound();
  if (item.soon) return <PageHeader title={item.label} description="Not built yet." />;
  return <PersonalBankingViewScreen view={view as CaseView} />;
}
