"use client";

import { ArrowLeft } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { SignOutButton } from "@/components/auth/sign-out-button";
import { ModelRoutingToggle } from "@/components/shared/model-routing-toggle";
import { ROLE_LABEL, type SessionUser } from "@/lib/session";
import { cn } from "@/lib/utils";
import { PILLARS, PILLAR_SLUG, navHref } from "@/lib/nav";
import type { Pillar } from "@/lib/types";

/** Left navigation of a mortgage copilot: the way back, product title and menu, as in Personal Banking. */
export function AppSidebar({ pillar, user = null }: { pillar: Pillar; user?: SessionUser | null }) {
  const pathname = usePathname();
  const config = PILLARS[pillar];

  return (
    <nav
      aria-label={`${config.title} navigation`}
      className="sticky top-0 flex h-screen w-64 shrink-0 flex-col gap-4 self-start overflow-y-auto border-r bg-sidebar px-3 py-5"
    >
      {user ? (
        <Link href="/" className="flex items-center gap-1.5 px-2 text-xs font-semibold text-muted-foreground hover:text-teal">
          <ArrowLeft className="size-3.5" />
          Home
        </Link>
      ) : null}
      <div className="px-2">
        <div className="font-heading text-base font-bold text-teal">{config.title}</div>
        <div className="mt-0.5 text-[11px] uppercase tracking-wider text-muted-foreground">
          Synthetic data only
        </div>
      </div>

      {/* Signed in, the other copilots are one step away in Home's menu. With the sample data
          nobody signs in and there is no Home screen, so this is the only way across. */}
      {user ? null : (
        <div role="group" aria-label="Switch copilot" className="grid grid-cols-2 gap-1 rounded-lg bg-accent p-1">
          {(Object.keys(PILLARS) as Pillar[]).map((key) => {
            const Icon = PILLARS[key].icon;
            return (
              <Link
                key={key}
                href={`/${PILLAR_SLUG[key]}`}
                aria-current={key === pillar ? "true" : undefined}
                className={cn(
                  "flex items-center justify-center gap-1.5 rounded-md px-2 py-1.5 text-xs font-semibold transition-colors",
                  key === pillar ? "bg-teal text-white shadow-sm" : "text-navy hover:bg-white/70",
                )}
              >
                <Icon className="size-3.5" />
                {PILLARS[key].shortTitle}
              </Link>
            );
          })}
        </div>
      )}

      <ul className="flex flex-col gap-0.5">
        {config.nav.map((item) => {
          const href = navHref(pillar, item.slug);
          const active = item.slug === "" ? pathname === href : pathname.startsWith(href);
          const Icon = item.icon;
          return (
            <li key={item.slug || "dashboard"}>
              <Link
                href={href}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "flex items-center gap-2.5 rounded-md px-3 py-2 text-sm transition-colors",
                  active
                    ? "bg-teal font-semibold text-white"
                    : "text-navy hover:bg-accent",
                )}
              >
                <Icon className="size-4 shrink-0" />
                <span className="truncate">{item.label}</span>
                {item.status === "soon" ? (
                  <span
                    className={cn(
                      "ml-auto text-[10px] uppercase tracking-wide",
                      active ? "text-white/70" : "text-muted-foreground",
                    )}
                  >
                    soon
                  </span>
                ) : null}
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
          <ModelRoutingToggle />
          <SignOutButton />
        </div>
      ) : null}
    </nav>
  );
}
