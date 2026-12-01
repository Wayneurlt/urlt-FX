"use client";
import * as React from "react";
import Link from "next/link";
import { AlertTriangle } from "lucide-react";
import { Button } from "@/components/ui/button";

/** Render error inside the authenticated shell: sidebar and header stay usable. */
export default function AppError({ error, reset }: { error: Error & { digest?: string }; reset: () => void }) {
  React.useEffect(() => {
    console.error(error);
  }, [error]);
  return (
    <div role="alert" className="mx-auto mt-10 max-w-md space-y-3 rounded-lg border border-loss/40 bg-loss/5 p-5 text-sm">
      <div className="flex items-center gap-2 font-semibold text-loss">
        <AlertTriangle className="size-4" aria-hidden="true" />
        This page failed to load
      </div>
      <p className="text-muted-foreground">
        Something unexpected came back from the server or the page hit a bug. Your session and any running bots are not
        affected.
      </p>
      {error.digest ? <p className="num text-xs text-muted-foreground">Reference: {error.digest}</p> : null}
      <div className="flex gap-2">
        <Button size="sm" onClick={reset}>
          Try again
        </Button>
        <Button size="sm" variant="outline" asChild>
          <Link href="/dashboard">Go to dashboard</Link>
        </Button>
      </div>
    </div>
  );
}
