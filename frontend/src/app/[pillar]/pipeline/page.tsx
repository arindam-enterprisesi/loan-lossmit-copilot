import { PipelineScreen } from "@/components/pipeline/pipeline-screen";

export default function Page({ params }: { params: Promise<{ pillar: string }> }) {
  return <PipelineScreen params={params} />;
}
