import { CreditScreen } from "@/components/credit/credit-screen";

export default function Page({ params }: { params: Promise<{ pillar: string }> }) {
  return <CreditScreen params={params} />;
}
