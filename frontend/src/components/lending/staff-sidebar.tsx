"use client";

import { ArrowLeft, Banknote,Home, LayoutDashboard, Landmark, MessageSquare, type LucideIcon } from "lucide-react";
import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { SignOutButton } from "@/components/auth/sign-out-button";
import { ModelRoutingToggle } from "@/components/shared/model-routing-toggle";
import { ROLE_LABEL, type SessionUser } from "@/lib/session";
import { cn } from "@/lib/utils";
import { PB_NAV, pbHref } from "./pb-nav";

export const WORKSPACE_LINKS: { href: string; label: string; icon: LucideIcon }[] = [
  { href: "/", label: "Home", icon: LayoutDashboard },
  { href: "/personal-banking", label: "Personal Banking", icon: Banknote },
  { href: "/underwriting", label: "Mortgage underwriting", icon: Landmark },
  { href: "/loss-mitigation", label: "Loss mitigation", icon: Home },
  { href: "/assistant", label: "Assistant", icon: MessageSquare },
];

interface Item {
  href: string;
  label: string;
  icon: LucideIcon;
  active: boolean;
  soon?: boolean;
}

/** Left navigation. Inside Personal Banking it is that copilot's own menu, like the mortgage ones. */
export function StaffSidebar({ user }: { user: SessionUser | null }) {
  const pathname = usePathname();
  const query = useSearchParams();
  const banking = pathname.startsWith("/personal-banking");
  // The application in view is carried from one menu entry to the next.
  const caseId = pathname.match(/^\/personal-banking\/cases\/([^/]+)/)?.[1] ?? query.get("case");

  const items: Item[] = banking
    ? PB_NAV.map(({ slug, label, icon, perCase, soon }) => ({
        href: perCase && caseId ? `${pbHref(slug)}?case=${caseId}` : pbHref(slug),
        label,
        icon,
        soon,
        active: slug ? pathname.startsWith(pbHref(slug)) : pathname === pbHref(slug),
      }))
    : WORKSPACE_LINKS.map((link) => ({
        ...link,
        active: link.href === "/" ? pathname === "/" : pathname.startsWith(link.href),
      }));
  const title = banking ? "Personal Banking Copilot" : "Lending Copilot";

  return (
    <nav aria-label={`${title} navigation`} className="sticky top-0 flex h-screen w-64 shrink-0 flex-col gap-4 self-start overflow-y-auto border-r bg-sidebar px-3 py-5">
      {banking ? (
        // The other copilots are one step away, in Home's menu.
        <Link href="/" className="flex items-center gap-1.5 px-2 text-xs font-semibold text-muted-foreground hover:text-teal">
          <ArrowLeft className="size-3.5" />
          Home
        </Link>
      ) : null}
      <div className="px-2">
        <div className="font-heading text-base font-bold text-teal">{title}</div>
        <div className="mt-0.5 text-[11px] uppercase tracking-wider text-muted-foreground">Synthetic data only</div>
      </div>
      <ul className="flex flex-col gap-0.5">
        {items.map(({ href, label, icon: Icon, active, soon }) => (
          <li key={label}>
            <Link
              href={href}
              aria-current={active ? "page" : undefined}
              className={cn("flex items-center gap-2.5 rounded-md px-3 py-2 text-sm", active ? "bg-teal font-semibold text-white" : "text-navy hover:bg-accent")}
            >
              <Icon className="size-4 shrink-0" />
              <span className="truncate">{label}</span>
              {soon ? <span className={cn("ml-auto text-[10px] uppercase tracking-wide", active ? "text-white/70" : "text-muted-foreground")}>soon</span> : null}
            </Link>
          </li>
        ))}
      </ul>
      {user ? (
        <div className="mt-auto space-y-2 border-t px-2 pt-4">
          <div>
            <div className="truncate text-sm font-semibold text-navy">{user.name}</div>
            <div className="text-xs text-muted-foreground">{ROLE_LABEL[user.role]}</div>
          </div>
          <ModelRoutingToggle />
          <SignOutButton />
        </div>
      ) : null}
    </nav>
  );
}
