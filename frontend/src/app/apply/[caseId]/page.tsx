import { redirect } from "next/navigation";
import { ApplicationScreen } from "@/components/portal/application-screen";
import { mocksOn } from "@/lib/backend-url";

export default async function Page({ params }: { params: Promise<{ caseId: string }> }) {
  if (mocksOn()) redirect("/");
  return <ApplicationScreen caseId={(await params).caseId} />;
}
