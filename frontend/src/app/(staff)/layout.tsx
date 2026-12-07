import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import { StaffSidebar } from "@/components/lending/staff-sidebar";
import { ToastProvider } from "@/components/shared/toast";
import { mocksOn } from "@/lib/backend-url";
import { homePathFor, parseSessionUser, pillarsFor, USER_COOKIE } from "@/lib/session";

/** Screens across all copilots. They need the real backend; with sample data the mortgage app shows. */
export default async function StaffLayout({ children }: { children: React.ReactNode }) {
  if (mocksOn()) redirect("/underwriting");
  const user = parseSessionUser((await cookies()).get(USER_COOKIE)?.value);
  if (!user) redirect("/login");
  if (pillarsFor(user.role).length === 0) redirect(homePathFor(user.role)); // a borrower
  return (
    <div className="flex min-h-screen">
      <StaffSidebar user={user} />
      <ToastProvider>
        <main className="min-w-0 flex-1 bg-background px-8 py-7">{children}</main>
      </ToastProvider>
    </div>
  );
}
