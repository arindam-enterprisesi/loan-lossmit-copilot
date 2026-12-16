import { redirect } from "next/navigation";
import { PortalHome } from "@/components/portal/portal-home";
import { mocksOn } from "@/lib/backend-url";

export default function Page() {
  if (mocksOn()) redirect("/");
  return <PortalHome />;
}
