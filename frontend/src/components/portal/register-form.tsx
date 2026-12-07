"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { ErrorNotice } from "@/components/shared/error-notice";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Labelled } from "@/components/lending/parts";

export function RegisterForm() {
  const router = useRouter();
  const [form, setForm] = useState({ name: "", email: "", password: "" });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (key: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) =>
    setForm((f) => ({ ...f, [key]: e.target.value }));

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const res = await fetch("/api/session/register", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(form),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as { message?: string };
        setError(body.message ?? "The account could not be created.");
        return;
      }
      router.replace("/apply");
      router.refresh();
    } catch {
      setError("The server could not be reached. Try again.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} aria-label="Create an account" className="space-y-4">
      {error ? <ErrorNotice message={error} /> : null}
      <Labelled label="Your name">
        <Input required value={form.name} onChange={set("name")} autoComplete="name" />
      </Labelled>
      <Labelled label="Email">
        <Input required type="email" value={form.email} onChange={set("email")} autoComplete="email" />
      </Labelled>
      <Labelled label="Password (at least 8 characters)">
        <Input required type="password" minLength={8} value={form.password} onChange={set("password")} autoComplete="new-password" />
      </Labelled>
      <Button type="submit" className="w-full" disabled={busy}>
        {busy ? "Creating…" : "Create account"}
      </Button>
      <p className="text-sm text-navy">
        Already have one?{" "}
        <Link href="/login" className="font-semibold text-teal underline">
          Sign in
        </Link>
      </p>
    </form>
  );
}
