import { Bot, Calculator, ClipboardCheck, FileText, FlaskConical, FolderOpen, LayoutDashboard, Mail, Repeat, type LucideIcon } from "lucide-react";

/** The Personal Banking menu. A view with `perCase` shows one part of the application picked on it. */
export const PB_NAV: { slug: string; label: string; icon: LucideIcon; perCase?: boolean; soon?: boolean }[] = [
  { slug: "", label: "Dashboard", icon: LayoutDashboard },
  { slug: "cases", label: "Cases", icon: FolderOpen },
  { slug: "documents", label: "Documents", icon: FileText, perCase: true },
  { slug: "affordability", label: "Affordability and policy", icon: Calculator, perCase: true },
  { slug: "checks", label: "Checks and exceptions", icon: ClipboardCheck, perCase: true },
  { slug: "revised-terms", label: "Revised terms", icon: Repeat, perCase: true },
  { slug: "underwriting-copilot", label: "Underwriting copilot", icon: Bot, perCase: true },
  { slug: "messages", label: "Messages", icon: Mail, perCase: true },
  { slug: "policy-lab", label: "Policy lab", icon: FlaskConical, soon: true },
];

export type CaseView = "all" | "documents" | "affordability" | "checks" | "revised-terms" | "underwriting-copilot" | "messages";

export const pbHref = (slug: string) => (slug ? `/personal-banking/${slug}` : "/personal-banking");

/** Where a case opens: a personal loan stays inside Personal Banking and its menu. */
export const casePath = (id: string, caseRef: string) =>
  caseRef.startsWith("PL-") ? `/personal-banking/cases/${id}` : `/files/${id}`;
