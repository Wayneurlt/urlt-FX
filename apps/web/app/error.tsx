"use client";
import * as React from "react";
import { AlertTriangle } from "lucide-react";
import { Button } from "@/components/ui/button";

/** Render error outside the authenticated shell (e.g. the login page). */
export default function RootError({ error, reset }: { error: Error & { digest?: string }; reset: () => void }) {
  React.useEffect(() => {
    console.error(error);
  }, [error]);
  return (
    <main className="flex min-h-screen items-center justify-center p-4">
      <div role="alert" className="w-full max-w-sm space-y-3 rounded-lg border border-border bg-surface p-6 text-sm shadow-xl">
        <div className="flex items-center gap-2 font-semibold text-loss">
          <AlertTriangle className="size-4" aria-hidden="true" />
          Something went wrong
        </div>
        <p className="text-muted-foreground">The page could not be displayed. Try again, or reload the browser tab.</p>
        {error.digest ? <p className="num text-xs text-muted-foreground">Reference: {error.digest}</p> : null}
        <Button size="sm" onClick={reset}>
          Try again
        </Button>
      </div>
    </main>
  );
}
