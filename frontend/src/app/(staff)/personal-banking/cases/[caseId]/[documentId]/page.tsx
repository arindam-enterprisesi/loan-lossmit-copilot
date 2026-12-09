import { ReviewWorkspace } from "@/components/documents/review-workspace";

export default async function Page({ params }: { params: Promise<{ caseId: string; documentId: string }> }) {
  const { caseId, documentId } = await params;
  return <ReviewWorkspace caseId={caseId} documentId={documentId} backHref={`/personal-banking/documents?case=${caseId}`} />;
}
