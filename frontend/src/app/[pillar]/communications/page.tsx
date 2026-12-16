import { CommunicationsScreen } from "@/components/communications/communications-screen";

export default function Page({ params }: { params: Promise<{ pillar: string }> }) {
  return <CommunicationsScreen params={params} />;
}
