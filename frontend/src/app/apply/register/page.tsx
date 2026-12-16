import { redirect } from "next/navigation";
import { RegisterForm } from "@/components/portal/register-form";
import { mocksOn } from "@/lib/backend-url";

export default function Page() {
  if (mocksOn()) redirect("/");
  return (
    <div className="mx-auto max-w-sm rounded-xl border bg-card p-6">
      <h1 className="mb-4 text-xl">Create an account</h1>
      <RegisterForm />
    </div>
  );
}
