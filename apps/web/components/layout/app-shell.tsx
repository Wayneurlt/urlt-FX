"use client";
import * as React from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";
import { CandlestickChart, Layers, Star } from "lucide-react";
import { AppHeader } from "./app-header";
import { NAV_ITEMS, SHARED_NAV, isActive, workspaceNav, type NavItem } from "./nav";
import { BOT_IDENTITIES, botIdentity, workspaceFromPath, workspaceHref } from "@/lib/bots";
import { useMe, useSession, SessionProvider } from "@/hooks/use-auth";
import { onUnauthorized, isApiError } from "@/lib/api/client";
import { ErrorState, LoadingBlock } from "@/components/common/states";
import { qk } from "@/lib/query-keys";
import { cn } from "@/lib/utils";

function NavList({
  items,
  pathname,
  collapsed,
  onNavigate,
  accentText,
  exactFirst = false,
}: {
  items: NavItem[];
  pathname: string;
  collapsed: boolean;
  onNavigate: (href: string) => void;
  accentText?: string;
  exactFirst?: boolean;
}) {
  return (
    <ul className="space-y-1 pl-3">
      {items.map((item, idx) => {
        const active = isActive(pathname, item.href, exactFirst && idx === 0);
        const Icon = item.icon;
        return (
          <li key={item.href}>
            <Link
              href={item.href}
              onClick={() => onNavigate(item.href)}
              aria-current={active ? "page" : undefined}
              title={collapsed ? item.label : undefined}
              data-nav-item
              className={cn(
                "group/nav relative z-10 flex items-center gap-3 rounded-l-full py-2.5 pr-3 pl-4 text-[11px] font-semibold uppercase tracking-[0.14em] text-sidebar-muted transition-colors duration-300",
                active ? cn("text-primary", accentText) : "hover:bg-sidebar-hover/70 hover:text-sidebar-foreground",
              )}
            >
              <Icon
                className={cn(
                  "size-4 shrink-0 transition-transform duration-300",
                  active ? "scale-110" : "group-hover/nav:translate-x-0.5",
                )}
                aria-hidden="true"
              />
              <span className={cn("truncate", collapsed && "lg:sr-only")}>{item.label}</span>
            </Link>
          </li>
        );
      })}
    </ul>
  );
}

/**
 * One highlight for the whole menu: a tab cut into the page (inverted corners above and below)
 * that glides to whichever item is current. Measured from the DOM, so it follows collapsing,
 * resizing and the per-bot menu without knowing the layout.
 */
function NavIndicator({ container, trigger }: { container: HTMLDivElement | null; trigger: unknown }) {
  const [box, setBox] = React.useState<{ top: number; left: number; height: number } | null>(null);
  const [animate, setAnimate] = React.useState(false);

  React.useLayoutEffect(() => {
    const el = container;
    if (!el) return;
    const measure = () => {
      const current = el.querySelector<HTMLElement>('[data-nav-item][aria-current="page"]');
      if (!current) return setBox(null);
      const c = el.getBoundingClientRect();
      const r = current.getBoundingClientRect();
      setBox({ top: r.top - c.top, left: r.left - c.left, height: r.height });
    };
    measure();
    // Re-measure on size changes (collapse, resize) and whenever the current item changes or the
    // menu is swapped (portfolio vs bot workspace), whatever the render timing.
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    const mo = new MutationObserver(measure);
    mo.observe(el, { subtree: true, childList: true, attributes: true, attributeFilter: ["aria-current"] });
    return () => {
      ro.disconnect();
      mo.disconnect();
    };
  }, [container, trigger]);

  // Place it without animating on first paint; animate every move after that.
  React.useEffect(() => {
    if (box && !animate) {
      const id = requestAnimationFrame(() => setAnimate(true));
      return () => cancelAnimationFrame(id);
    }
  }, [box, animate]);

  return (
    <span
      aria-hidden="true"
      className={cn(
        "pointer-events-none absolute top-0 right-0 rounded-l-full bg-background shadow-[-6px_0_14px_-10px_rgb(0_0_0/0.35)]",
        "before:absolute before:right-0 before:-top-4 before:size-4 before:bg-[radial-gradient(circle_at_0_0,transparent_16px,var(--color-background)_16.5px)]",
        "after:absolute after:right-0 after:-bottom-4 after:size-4 after:bg-[radial-gradient(circle_at_0_100%,transparent_16px,var(--color-background)_16.5px)]",
        animate && "transition-[transform,height,left,opacity] duration-500 ease-[cubic-bezier(0.22,1.25,0.36,1)]",
        box ? "opacity-100" : "opacity-0",
      )}
      style={{ left: box?.left ?? 12, height: box?.height ?? 40, transform: `translateY(${box?.top ?? 0}px)` }}
    />
  );
}

/** Signed-in operator: initials avatar with a gold ring, name and role. */
function ProfileBlock({ collapsed }: { collapsed: boolean }) {
  const { user, isAdmin } = useSession();
  const name = user.display_name?.trim() || user.username;
  const initials =
    name
      .split(/[\s._-]+/)
      .filter(Boolean)
      .slice(0, 2)
      .map((p) => p[0]?.toUpperCase())
      .join("") || "?";
  return (
    <div className={cn("flex flex-col items-center px-4 pt-2 pb-5 text-center", collapsed && "lg:px-2 lg:pb-4")}>
      <span
        className={cn(
          "grid size-16 place-items-center rounded-full bg-sidebar-hover text-lg font-semibold tracking-wide ring-2 ring-accent ring-offset-4 ring-offset-sidebar",
          collapsed && "lg:size-9 lg:text-xs lg:ring-offset-2",
        )}
        aria-hidden="true"
      >
        {initials}
      </span>
      <div className={cn("mt-4 min-w-0 max-w-full", collapsed && "lg:sr-only")}>
        <p className="truncate text-sm font-semibold uppercase tracking-[0.14em]">{name}</p>
        <span className="mt-2 inline-flex items-center gap-1 rounded-full bg-black/15 px-2.5 py-0.5 text-[10px] font-semibold uppercase tracking-[0.14em] text-accent">
          <Star className="size-3 fill-current" aria-hidden="true" />
          {isAdmin ? "Admin" : "Viewer"}
        </span>
      </div>
    </div>
  );
}

/** Choose what you are working on: the whole portfolio or exactly one bot. */
function WorkspaceSwitcher({ current, collapsed, onNavigate }: { current: string | null; collapsed: boolean; onNavigate: () => void }) {
  const options = [
    { id: null, href: "/dashboard", label: "Portfolio (both bots)", icon: Layers, dot: "bg-accent" },
    ...BOT_IDENTITIES.map((b) => ({ id: b.id, href: workspaceHref(b.id), label: b.short, icon: b.icon, dot: b.solid })),
  ];
  return (
    <div className="px-3 pb-3">
      <p className={cn("px-2 pb-2 text-[10px] font-semibold uppercase tracking-[0.16em] text-sidebar-muted", collapsed && "lg:sr-only")}>
        Workspace
      </p>
      <ul className="space-y-1 rounded-2xl bg-black/10 p-1" aria-label="Workspace">
        {options.map((o) => {
          const active = o.id === current;
          const Icon = o.icon;
          return (
            <li key={o.href}>
              <Link
                href={o.href}
                onClick={onNavigate}
                aria-current={active ? "true" : undefined}
                title={collapsed ? o.label : undefined}
                className={cn(
                  "flex items-center gap-2 rounded-full px-2.5 py-1.5 text-xs transition-colors",
                  active
                    ? "bg-sidebar-foreground font-semibold text-primary shadow-sm"
                    : "text-sidebar-muted hover:bg-sidebar-hover hover:text-sidebar-foreground",
                )}
              >
                <span className="relative shrink-0">
                  <Icon className="size-4" aria-hidden="true" />
                  <span className={cn("absolute -right-0.5 -bottom-0.5 size-1.5 rounded-full ring-1 ring-sidebar", o.dot)} aria-hidden="true" />
                </span>
                <span className={cn("truncate", collapsed && "lg:sr-only")}>{o.label}</span>
              </Link>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function Sidebar({ collapsed, mobileOpen, onNavigate }: { collapsed: boolean; mobileOpen: boolean; onNavigate: () => void }) {
  const pathname = usePathname();
  const wsId = workspaceFromPath(pathname);
  const ws = wsId && BOT_IDENTITIES.some((b) => b.id === wsId) ? botIdentity(wsId) : null;
  // Held in state, not a ref: a parent ref is attached only after its children's layout effects run.
  const [navEl, setNavEl] = React.useState<HTMLDivElement | null>(null);
  // The highlight moves on click, not when the next page has finished loading.
  const [pending, setPending] = React.useState<string | null>(null);
  React.useEffect(() => setPending(null), [pathname]);
  const current = pending ?? pathname;
  const go = React.useCallback(
    (href: string) => {
      setPending(href);
      onNavigate();
    },
    [onNavigate],
  );
  return (
    <nav
      aria-label="Main navigation"
      className={cn(
        "fixed inset-y-0 left-0 z-40 flex flex-col bg-sidebar text-sidebar-foreground shadow-xl transition-[width,transform] duration-300 ease-out lg:sticky lg:shadow-none lg:top-0 lg:h-screen lg:translate-x-0",
        collapsed ? "lg:w-16" : "lg:w-60",
        mobileOpen ? "w-64 translate-x-0" : "w-64 -translate-x-full",
      )}
    >
      <div className="flex h-14 shrink-0 items-center gap-2 px-5">
        <CandlestickChart className="size-5 shrink-0 text-accent" aria-hidden="true" />
        <span className={cn("text-sm font-semibold uppercase tracking-[0.18em]", collapsed && "lg:sr-only")}>urlt-FX</span>
      </div>
      <div className="flex-1 overflow-x-hidden overflow-y-auto pb-4">
        <ProfileBlock collapsed={collapsed} />
        <WorkspaceSwitcher current={ws?.id ?? null} collapsed={collapsed} onNavigate={onNavigate} />
        <div ref={setNavEl} className="relative space-y-5 pt-2">
          <NavIndicator container={navEl} trigger={`${current}|${collapsed}|${ws?.id ?? ""}`} />
          {ws ? (
            <>
              <div>
                <p className={cn("flex items-center gap-1.5 px-5 pb-1.5 text-[10px] font-semibold uppercase tracking-[0.16em] text-sidebar-muted", collapsed && "lg:sr-only")}>
                  <span className={cn("size-1.5 rounded-full", ws.solid)} aria-hidden="true" />
                  {ws.short} bot
                </p>
                <NavList items={workspaceNav(ws.id)} pathname={current} collapsed={collapsed} onNavigate={go} accentText={ws.text} exactFirst />
              </div>
              <div>
                <p className={cn("px-5 pb-1.5 text-[10px] font-semibold uppercase tracking-[0.16em] text-sidebar-muted", collapsed && "lg:sr-only")}>
                  Account (shared)
                </p>
                <NavList items={SHARED_NAV} pathname={current} collapsed={collapsed} onNavigate={go} />
              </div>
            </>
          ) : (
            <NavList items={NAV_ITEMS} pathname={current} collapsed={collapsed} onNavigate={go} />
          )}
        </div>
      </div>
    </nav>
  );
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const me = useMe();
  const qc = useQueryClient();
  const [collapsed, setCollapsed] = React.useState(false);
  const [mobileOpen, setMobileOpen] = React.useState(false);

  // Phone menu: Escape closes it, like the backdrop.
  React.useEffect(() => {
    if (!mobileOpen) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setMobileOpen(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [mobileOpen]);

  React.useEffect(() => {
    onUnauthorized(() => {
      // Drop the cached session so /login doesn't treat the expired user as still signed in.
      qc.removeQueries({ queryKey: qk.me });
      router.replace(`/login?next=${encodeURIComponent(pathname)}`);
    });
    return () => onUnauthorized(null);
  }, [qc, router, pathname]);

  const unauthorized = isApiError(me.error) && me.error.status === 401;
  React.useEffect(() => {
    if (unauthorized) router.replace(`/login?next=${encodeURIComponent(pathname)}`);
  }, [unauthorized, router, pathname]);

  if (me.isLoading || unauthorized) {
    return (
      <div className="mx-auto max-w-md p-10">
        <LoadingBlock rows={3} />
      </div>
    );
  }
  if (me.error || !me.data) {
    return (
      <div className="mx-auto max-w-md p-10">
        <ErrorState error={me.error ?? new Error("Session unavailable")} onRetry={() => void me.refetch()} />
      </div>
    );
  }

  function toggle() {
    if (typeof window !== "undefined" && window.matchMedia("(min-width: 1024px)").matches) setCollapsed((c) => !c);
    else setMobileOpen((o) => !o);
  }

  return (
    <SessionProvider user={me.data.user}>
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:fixed focus:left-2 focus:top-2 focus:z-50 focus:rounded focus:bg-primary focus:px-3 focus:py-1"
      >
        Skip to content
      </a>
      <div className="flex min-h-screen">
        <Sidebar collapsed={collapsed} mobileOpen={mobileOpen} onNavigate={() => setMobileOpen(false)} />
        {mobileOpen ? (
          <div className="fixed inset-0 z-30 bg-primary/40 backdrop-blur-[1px] lg:hidden" aria-hidden="true" onClick={() => setMobileOpen(false)} />
        ) : null}
        <div className="flex min-w-0 flex-1 flex-col">
          <AppHeader onToggleSidebar={toggle} />
          <main id="main" className="min-w-0 flex-1 px-3 pt-4 pb-8 sm:px-5 lg:px-7 lg:pt-6">
            {children}
          </main>
        </div>
      </div>
    </SessionProvider>
  );
}
