"use client";

import { Banknote, Home, LayoutDashboard, Landmark, MessageSquare, type LucideIcon } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { SignOutButton } from "@/components/auth/sign-out-button";
import { ROLE_LABEL, type SessionUser } from "@/lib/session";
import { cn } from "@/lib/utils";

export const WORKSPACE_LINKS: { href: string; label: string; icon: LucideIcon }[] = [
  { href: "/", label: "Home", icon: LayoutDashboard },
  { href: "/personal-banking", label: "Personal Banking", icon: Banknote },
  { href: "/underwriting", label: "Mortgage underwriting", icon: Landmark },
  { href: "/loss-mitigation", label: "Loss mitigation", icon: Home },
  { href: "/assistant", label: "Assistant", icon: MessageSquare },
];

export function StaffSidebar({ user }: { user: SessionUser | null }) {
  const pathname = usePathname();
  return (
    <nav aria-label="Lending Copilot navigation" className="flex w-60 shrink-0 flex-col gap-4 border-r bg-sidebar px-3 py-5">
      <div className="px-2">
        <div className="font-heading text-base font-bold text-teal">Lending Copilot</div>
        <div className="mt-0.5 text-[11px] uppercase tracking-wider text-muted-foreground">Synthetic data only</div>
      </div>
      <ul className="flex flex-col gap-0.5">
        {WORKSPACE_LINKS.map(({ href, label, icon: Icon }) => {
          const active = href === "/" ? pathname === "/" : pathname.startsWith(href);
          return (
            <li key={href}>
              <Link
                href={href}
                aria-current={active ? "page" : undefined}
                className={cn("flex items-center gap-2.5 rounded-md px-3 py-2 text-sm", active ? "bg-teal font-semibold text-white" : "text-navy hover:bg-accent")}
              >
                <Icon className="size-4 shrink-0" />
                {label}
              </Link>
            </li>
          );
        })}
      </ul>
      {user ? (
        <div className="mt-auto space-y-2 border-t px-2 pt-4">
          <div>
            <div className="truncate text-sm font-semibold text-navy">{user.name}</div>
            <div className="text-xs text-muted-foreground">{ROLE_LABEL[user.role]}</div>
          </div>
          <SignOutButton />
        </div>
      ) : null}
    </nav>
  );
}
