"use client";
import * as React from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { CandlestickChart } from "lucide-react";
import { LoginForm, safeNext } from "@/features/auth/login-form";
import { authApi } from "@/lib/api/endpoints";
import { qk } from "@/lib/query-keys";

function LoginInner() {
  const router = useRouter();
  const params = useSearchParams();
  const next = params.get("next");
  const prefetch = React.useCallback((to: string) => router.prefetch(to), [router]);

  // Already signed in (e.g. opened /login in a new tab): skip the form. Always re-check with the
  // server so a cached-but-expired session can't bounce the user between /login and the app.
  const me = useQuery({ queryKey: qk.me, queryFn: authApi.me, retry: false, refetchOnMount: "always", staleTime: 0 });
  const signedIn = me.status === "success" && !me.isFetching;
  React.useEffect(() => {
    if (signedIn) router.replace(safeNext(next));
  }, [signedIn, router, next]);

  if (signedIn) {
    return (
      <p role="status" aria-live="polite" className="py-6 text-sm text-muted-foreground">
        Signed in. Redirecting…
      </p>
    );
  }
  return <LoginForm next={next} onSuccess={(to) => router.replace(to)} onPrefetch={prefetch} />;
}

export default function LoginPage() {
  return (
    <main className="flex min-h-screen items-center justify-center p-4">
      <div className="w-full max-w-sm rounded-lg border border-border bg-surface p-6 shadow-xl">
        <div className="mb-5 flex items-center gap-2">
          <CandlestickChart className="size-5 text-primary" aria-hidden="true" />
          <h1 className="text-base font-semibold">urlt-FX operations</h1>
        </div>
        <React.Suspense fallback={null}>
          <LoginInner />
        </React.Suspense>
        <p className="mt-4 text-xs text-muted-foreground">Authorised operators only. Sessions use secure cookies.</p>
      </div>
    </main>
  );
}
