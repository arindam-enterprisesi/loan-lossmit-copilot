import { FileScreen } from "@/components/lending/file-screen";

export default async function Page({ params }: { params: Promise<{ caseId: string }> }) {
  return <FileScreen caseId={(await params).caseId} />;
}
