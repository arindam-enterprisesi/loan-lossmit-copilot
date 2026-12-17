"use client";

import { useSyncExternalStore } from "react";
import { routingOn, setRouting, subscribeRouting } from "@/lib/model-routing";

/** Lets a member of staff have a lighter or stronger model picked for each task they start. */
export function ModelRoutingToggle() {
  const on = useSyncExternalStore(subscribeRouting, routingOn, () => false);
  return (
    <label className="flex cursor-pointer items-center gap-2 text-xs text-navy">
      <input type="checkbox" className="size-3.5 accent-teal" checked={on} onChange={(e) => setRouting(e.target.checked)} />
      Use model routing
    </label>
  );
}
