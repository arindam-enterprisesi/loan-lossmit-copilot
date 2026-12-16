"use client";

import { MoreHorizontal, Pin, PinOff, Trash2 } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import type { ChatSummary } from "@/lib/lending";
import { cn } from "@/lib/utils";
import { Section } from "./parts";

/** The earlier conversations. Each can be opened, pinned to the top, or deleted after a confirmation. */
export function ChatHistory({
  items,
  current,
  busy,
  onOpen,
  onPin,
  onDelete,
}: {
  items: ChatSummary[];
  current: string | null;
  busy: boolean;
  onOpen: (id: string) => void;
  onPin: (id: string, pinned: boolean) => void;
  onDelete: (id: string) => void;
}) {
  const [doomed, setDoomed] = useState<ChatSummary | null>(null);

  return (
    // Stays in view while a long conversation scrolls, and scrolls by itself when the list is long.
    <Section title="Earlier" className="lg:sticky lg:top-4 lg:max-h-[calc(100vh-2rem)] lg:self-start lg:overflow-y-auto">
      <ul className="space-y-1">
        {items.map((c) => (
          <li key={c.id} className={cn("group flex items-center gap-1 rounded hover:bg-accent", c.id === current && "bg-accent")}>
            <button
              type="button"
              onClick={() => onOpen(c.id)}
              className={cn("min-w-0 flex-1 truncate px-2 py-1 text-left text-sm", c.id === current && "font-semibold")}
            >
              {c.title}
            </button>
            {c.pinned ? <Pin role="img" aria-label="Pinned" className="size-3.5 shrink-0 text-muted-foreground" /> : null}
            <DropdownMenu>
              <DropdownMenuTrigger
                aria-label={`Options for ${c.title}`}
                // Shown on hover or keyboard focus; always on a screen that cannot hover.
                className="shrink-0 rounded p-1 text-muted-foreground opacity-0 group-hover:opacity-100 hover:text-navy focus-visible:opacity-100 data-popup-open:opacity-100 [@media(hover:none)]:opacity-100"
              >
                <MoreHorizontal className="size-4" />
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="w-40">
                <DropdownMenuItem className="gap-2 px-2 py-1.5" onClick={() => onPin(c.id, !c.pinned)}>
                  {c.pinned ? <PinOff /> : <Pin />}
                  {c.pinned ? "Unpin" : "Pin"}
                </DropdownMenuItem>
                <DropdownMenuSeparator />
                <DropdownMenuItem variant="destructive" className="gap-2 px-2 py-1.5" disabled={busy && c.id === current} onClick={() => setDoomed(c)}>
                  <Trash2 />
                  Delete
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </li>
        ))}
      </ul>
      <Dialog open={doomed !== null} onOpenChange={(open) => !open && setDoomed(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Delete this conversation?</DialogTitle>
            <DialogDescription>“{doomed?.title}” and its answers will be removed. This cannot be undone.</DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setDoomed(null)}>
              Cancel
            </Button>
            <Button
              variant="destructive"
              onClick={() => {
                if (doomed) onDelete(doomed.id);
                setDoomed(null);
              }}
            >
              Delete
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </Section>
  );
}
