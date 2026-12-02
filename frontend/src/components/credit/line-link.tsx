import Link from "next/link";
import { lineRange } from "@/lib/credit";
import { documentHref } from "@/lib/income";

interface LineLinkProps {
  /** The credit report document, when the backend says which. Without it the lines are shown as text. */
  documentId: string | null;
  caseId: string;
  pillarSlug: string;
  lineIds: string[];
}

/** "line p1-L9" or "lines p1-L11 to p1-L14", opening the report page that shows them. */
export function LineLink({ documentId, caseId, pillarSlug, lineIds }: LineLinkProps) {
  if (lineIds.length === 0) return <span className="text-muted-foreground">—</span>;
  const text = `${lineIds.length > 1 ? "lines" : "line"} ${lineRange(lineIds)}`;
  return documentId ? (
    <Link href={documentHref(pillarSlug, caseId, documentId)} className="underline underline-offset-2">
      {text}
    </Link>
  ) : (
    <span>{text}</span>
  );
}
