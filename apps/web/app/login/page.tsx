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
      <div className="grid w-full max-w-3xl overflow-hidden rounded-[28px] bg-surface shadow-card ring-1 ring-border/60 md:grid-cols-[1fr_1.1fr]">
        <section className="relative hidden flex-col justify-between overflow-hidden bg-sidebar p-8 text-sidebar-foreground md:flex" aria-hidden="true">
          <div className="flex items-center gap-2">
            <CandlestickChart className="size-5 text-accent" />
            <span className="text-sm font-semibold uppercase tracking-[0.18em]">urlt-FX</span>
          </div>
          <div className="relative z-10">
            <p className="text-[10px] font-semibold uppercase tracking-[0.2em] text-sidebar-muted">Operations terminal</p>
            <p className="mt-3 text-2xl leading-snug font-light">
              Two bots, one risk engine, <span className="font-semibold text-accent">every trade accounted for.</span>
            </p>
          </div>
          <div className="relative z-10 flex gap-2 text-[10px] font-semibold uppercase tracking-[0.14em]">
            <span className="rounded-full bg-accent px-3 py-1 text-accent-foreground">News &amp; Volatility</span>
            <span className="rounded-full bg-black/15 px-3 py-1 text-sidebar-muted">Daily Trading</span>
          </div>
          {/* Decorative rings, echoing the sidebar's avatar ring. */}
          <span className="pointer-events-none absolute -right-28 -bottom-32 size-72 rounded-full border-[28px] border-sidebar-hover/70" />
          <span className="pointer-events-none absolute right-6 bottom-8 size-14 rounded-full border-[6px] border-accent/25" />
        </section>
        <section className="p-6 sm:p-9">
          <div className="mb-6 flex items-center gap-2 md:hidden">
            <CandlestickChart className="size-5 text-primary" aria-hidden="true" />
            <span className="text-sm font-semibold uppercase tracking-[0.18em]">urlt-FX</span>
          </div>
          <h1 className="text-xl font-semibold uppercase tracking-[0.08em]">Sign in</h1>
          <p className="mt-1 mb-6 text-xs text-muted-foreground">Authorised operators only. Sessions use secure cookies.</p>
          <React.Suspense fallback={null}>
            <LoginInner />
          </React.Suspense>
        </section>
      </div>
    </main>
  );
}
