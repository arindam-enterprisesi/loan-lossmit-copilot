import { cookies } from "next/headers";
import { SignOutButton } from "@/components/auth/sign-out-button";
import { parseSessionUser, USER_COOKIE } from "@/lib/session";

export const metadata = { title: "Apply · Lending Copilot" };

/** The borrower portal. It has no staff navigation: a borrower sees only their own applications. */
export default async function ApplyLayout({ children }: { children: React.ReactNode }) {
  const user = parseSessionUser((await cookies()).get(USER_COOKIE)?.value);
  return (
    <div className="min-h-screen bg-background">
      <header className="flex flex-wrap items-center justify-between gap-2 border-b bg-card px-6 py-3">
        <div>
          <div className="font-heading text-lg font-bold text-teal">Borrower portal</div>
          <div className="text-[11px] uppercase tracking-wider text-muted-foreground">Demonstration only. Use made-up information.</div>
        </div>
        {user ? (
          <div className="flex items-center gap-3 text-sm text-navy">
            <span>{user.name}</span>
            <SignOutButton className="w-auto" />
          </div>
        ) : null}
      </header>
      <main className="mx-auto max-w-3xl px-4 py-6">{children}</main>
    </div>
  );
}
