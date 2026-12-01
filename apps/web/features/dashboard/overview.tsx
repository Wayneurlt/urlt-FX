"use client";
import * as React from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  ArrowRight,
  Bell,
  CheckCircle2,
  FlaskConical,
  History,
  MessageSquare,
  OctagonX,
  ShieldAlert,
  type LucideIcon,
} from "lucide-react";
import { botsApi, dashboardApi } from "@/lib/api/endpoints";
import { qk, REFETCH } from "@/lib/query-keys";
import { PageHeader, Section, StatCard } from "@/components/common/misc";
import { EmptyState, ErrorState, LoadingBlock, StaleNotice } from "@/components/common/states";
import {
  BotStatusBadge,
  DataSourceBadge,
  GenericStatusBadge,
  HealthBadge,
  OriginBadge,
  SeverityBadge,
  SideLabel,
  SimulatedTag,
} from "@/components/common/labels";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/table";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { useSession, useTimeFormat } from "@/hooks/use-auth";
import { useSystemStatus } from "@/hooks/use-system-status";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { BotControls } from "@/features/bots/bot-controls";
import { ShutdownDialog } from "@/features/bots/shutdown-dialog";
import { cn, fmtMoney, fmtNumber, fmtPct, fmtPrice, fmtRatioPct, fmtSigned, humanize, isNum, pnlClass } from "@/lib/utils";
import type { Bot, BotBrief, DashboardSummary, HealthCheck, PerformanceSummary } from "@/types/api";
import { botIdentity, workspaceHref } from "@/lib/bots";
import { DashboardChartsPanel } from "./charts-panel";

const PERF_FIELDS: { key: keyof Omit<PerformanceSummary, "insufficient">; label: string; kind: "money" | "pct" | "ratio" | "num" | "int" }[] = [
  { key: "week_pnl", label: "Week P/L", kind: "money" },
  { key: "month_pnl", label: "Month P/L", kind: "money" },
  { key: "total_return_pct", label: "Total return", kind: "pct" },
  { key: "max_drawdown_pct", label: "Max drawdown", kind: "pct" },
  { key: "win_rate", label: "Win rate", kind: "ratio" },
  { key: "profit_factor", label: "Profit factor", kind: "num" },
  { key: "average_trade", label: "Average trade", kind: "money" },
  { key: "completed_trades", label: "Completed trades", kind: "int" },
];

export function PerformanceCards({ perf, currency }: { perf: PerformanceSummary; currency: string }) {
  return (
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
      {PERF_FIELDS.map((f) => {
        const v = perf[f.key];
        const insufficient = !isNum(v) || perf.insufficient?.includes(f.key);
        let display: string;
        if (insufficient) display = "Not enough history";
        else if (f.kind === "money") display = fmtSigned(v, 2);
        else if (f.kind === "pct") display = fmtPct(v);
        else if (f.kind === "ratio") display = fmtRatioPct(v);
        else if (f.kind === "int") display = fmtNumber(v, 0);
        else display = fmtNumber(v, 2);
        return (
          <StatCard
            key={f.key}
            label={f.label}
            value={display}
            hint={!insufficient && f.kind === "money" ? currency : undefined}
            valueClassName={insufficient ? "text-sm font-normal text-muted-foreground" : f.kind === "money" ? pnlClass(v) : undefined}
          />
        );
      })}
    </div>
  );
}

export function AccountCards({ summary }: { summary: DashboardSummary }) {
  const a = summary.account;
  const tag = (
    <span className="flex gap-1">
      <SimulatedTag simulated={a.simulated} />
    </span>
  );
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        <span>Account{a.label ? `: ${a.label}` : ""}</span>
        <SimulatedTag simulated={a.simulated} />
        <DataSourceBadge source={a.data_source} />
      </div>
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
        <StatCard label="Balance" value={fmtMoney(a.balance, a.currency)} tag={tag} />
        <StatCard label="Equity" value={fmtMoney(a.equity, a.currency)} tag={tag} />
        <StatCard label="Floating P/L" value={fmtSigned(a.floating_pnl)} valueClassName={pnlClass(a.floating_pnl)} hint={a.currency} />
        <StatCard label="Daily P/L" value={fmtSigned(a.daily_pnl)} valueClassName={pnlClass(a.daily_pnl)} hint={a.currency} />
        <StatCard label="Drawdown" value={fmtPct(a.drawdown_pct)} />
        <StatCard label="Free margin" value={fmtMoney(a.free_margin, a.currency)} hint={a.margin_level !== null ? `Margin level ${fmtPct(a.margin_level, 0)}` : undefined} />
      </div>
      <div className="flex flex-wrap gap-4 text-xs text-muted-foreground">
        <span>
          Open positions: <Link className="num text-foreground hover:underline" href="/positions">{summary.open_positions}</Link>
        </span>
        <span>
          Active cycles: <span className="num text-foreground">{summary.active_cycles}</span>
        </span>
        <span>
          Realized P/L: <span className={`num ${pnlClass(a.realized_pnl)}`}>{fmtSigned(a.realized_pnl)}</span>
        </span>
      </div>
    </div>
  );
}

/** Shortcuts to the things an operator does most, with live counts. */
export function QuickActions({ summary }: { summary: DashboardSummary }) {
  const status = useSystemStatus();
  const unread = status.data?.unread_notifications ?? 0;
  const breakers = summary.active_breakers.length;
  const items: { href: string; label: string; icon: LucideIcon; count?: number; danger?: boolean }[] = [
    { href: "/positions", label: "Open positions", icon: Activity, count: summary.open_positions },
    { href: "/trades", label: "Trade history", icon: History },
    { href: "/backtests", label: "Run backtest", icon: FlaskConical },
    breakers
      ? { href: "/risk", label: "Review breakers", icon: ShieldAlert, count: breakers, danger: true }
      : { href: "/risk", label: "Risk limits", icon: ShieldAlert },
    { href: "/notifications", label: "Alerts", icon: Bell, count: unread || undefined },
    { href: "/assistant", label: "Ask assistant", icon: MessageSquare },
  ];
  return (
    <nav aria-label="Quick actions" className="grid grid-cols-2 gap-2 sm:grid-cols-3 xl:grid-cols-6">
      {items.map((i) => {
        const Icon = i.icon;
        return (
          <Link
            key={i.href}
            href={i.href}
            className="group flex min-w-0 items-center gap-2.5 rounded-full bg-surface py-1.5 pr-3 pl-1.5 shadow-card ring-1 ring-border/60 transition-shadow hover:ring-primary/40"
          >
            <span
              className={cn(
                "grid size-8 shrink-0 place-items-center rounded-full transition-colors",
                i.danger ? "bg-loss/10 text-loss" : "bg-muted text-primary group-hover:bg-primary group-hover:text-primary-foreground",
              )}
            >
              <Icon className="size-4" aria-hidden="true" />
            </span>
            <span className="min-w-0 flex-1 truncate text-[10.5px] font-semibold uppercase tracking-widest">{i.label}</span>
            {i.count !== undefined ? (
              <span
                className={cn(
                  "shrink-0 rounded-full px-2 text-[11px] leading-5 font-semibold num",
                  i.danger ? "bg-loss text-white" : "bg-accent/30 text-accent-foreground",
                )}
              >
                {i.count > 99 ? "99+" : i.count}
              </span>
            ) : null}
          </Link>
        );
      })}
    </nav>
  );
}

function BotQuickCard({ brief, bot, liveEnvironment }: { brief: BotBrief; bot?: Bot; liveEnvironment: boolean }) {
  const { isAdmin } = useSession();
  const [shutdownOpen, setShutdownOpen] = React.useState(false);
  const id = botIdentity(brief.id);
  const Icon = id.icon;
  const href = workspaceHref(id.id);
  return (
    <Card className={cn("flex min-w-0 flex-col gap-3.5 border-l-4 p-4", id.border)} data-testid={`dashboard-bot-${brief.id}`}>
      <div className="flex items-start gap-3">
        <span className={cn("grid size-10 shrink-0 place-items-center rounded-full border", id.chip)}>
          <Icon className="size-5" aria-hidden="true" />
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <Link href={href} className="truncate text-sm font-semibold uppercase tracking-[0.08em] hover:underline">
              {brief.name}
            </Link>
            <BotStatusBadge status={bot?.status ?? brief.status} />
            {bot && !bot.enabled ? <Badge variant="muted">Disabled</Badge> : null}
          </div>
          <p className="mt-0.5 truncate text-xs text-muted-foreground">
            {bot ? `${bot.instruments.join(", ") || "No instruments"} · ${bot.timeframe ?? "—"}` : humanize(brief.kind)}
          </p>
        </div>
        <Button asChild size="xs" variant="accent" className="shrink-0">
          <Link href={href} aria-label={`Open ${brief.name} workspace`}>
            <span className="hidden text-[10px] uppercase tracking-[0.14em] sm:inline">Open</span>
            <ArrowRight />
          </Link>
        </Button>
      </div>
      <dl className="grid grid-cols-3 gap-2 rounded-md bg-muted/70 px-3 py-2">
        <div className="min-w-0">
          <dt className="truncate text-[10px] font-semibold uppercase tracking-[0.12em] text-muted-foreground">Today</dt>
          <dd className={cn("text-sm font-medium num", pnlClass(brief.daily_pnl))}>{fmtSigned(brief.daily_pnl)}</dd>
        </div>
        <div className="min-w-0">
          <dt className="truncate text-[10px] font-semibold uppercase tracking-[0.12em] text-muted-foreground">Positions</dt>
          <dd className="text-sm font-medium num">{bot?.open_positions ?? "—"}</dd>
        </div>
        <div className="min-w-0">
          <dt className="truncate text-[10px] font-semibold uppercase tracking-[0.12em] text-muted-foreground">Cycles</dt>
          <dd className="text-sm font-medium num">{bot?.active_cycles ?? "—"}</dd>
        </div>
      </dl>
      {bot?.last_error ? (
        <p role="alert" className="truncate rounded-md border border-loss/40 bg-loss/5 px-2 py-1 text-xs text-loss" title={bot.last_error}>
          Last error: {bot.last_error}
        </p>
      ) : null}
      {!isAdmin ? (
        <p className="text-xs text-muted-foreground">Read-only (viewer)</p>
      ) : bot ? (
        <div className="flex flex-wrap items-start justify-between gap-2">
          <BotControls bot={bot} liveEnvironment={liveEnvironment} />
          <Button size="xs" variant="outline" onClick={() => setShutdownOpen(true)}>
            <OctagonX />
            Shutdown
          </Button>
          <ShutdownDialog bot={bot} open={shutdownOpen} onOpenChange={setShutdownOpen} />
        </div>
      ) : (
        <Skeleton className="h-7 w-48 shadow-none" />
      )}
    </Card>
  );
}

/** One card per bot with its controls, so the common actions never need a page change. */
export function BotWorkspaceCards({ bots }: { bots: DashboardSummary["bots"] }) {
  // Controls need the full bot (allowed actions); the summary only carries a brief.
  const full = useQuery({ queryKey: qk.bots, queryFn: botsApi.list, refetchInterval: REFETCH.live });
  const live = useSystemStatus().data?.environment === "live";
  if (bots.length === 0) return <EmptyState title="No bots configured" />;
  return (
    <section aria-label="Bot workspaces" className="grid grid-cols-1 gap-3 lg:grid-cols-2">
      {bots.map((b) => (
        <BotQuickCard key={b.id} brief={b} bot={full.data?.find((x) => x.id === b.id)} liveEnvironment={live} />
      ))}
    </section>
  );
}

/** Health at a glance: one line when everything is fine, details only for what is not. */
function HealthSummary({ checks }: { checks: HealthCheck[] }) {
  const t = useTimeFormat();
  if (checks.length === 0) return <EmptyState title="No health checks reported" />;
  const bad = checks.filter((h) => h.state !== "ok");
  if (bad.length === 0) {
    return (
      <p className="flex items-center gap-2 py-2 text-sm text-profit">
        <CheckCircle2 className="size-4" aria-hidden="true" />
        All {checks.length} checks healthy
      </p>
    );
  }
  return (
    <ul className="divide-y divide-border/60">
      {bad.map((h) => (
        <li key={h.name} className="flex flex-wrap items-center gap-x-2 gap-y-0.5 py-2 text-sm">
          <HealthBadge state={h.state} />
          <span className="font-medium">{humanize(h.name)}</span>
          <span className="ml-auto text-xs text-muted-foreground num">last ok {t.dt(h.last_success)}</span>
          {h.detail ? <p className="w-full text-xs text-muted-foreground">{h.detail}</p> : null}
        </li>
      ))}
      <li className="pt-2 text-xs text-muted-foreground">{checks.length - bad.length} other checks healthy</li>
    </ul>
  );
}

function OverviewSkeleton() {
  return (
    <div className="space-y-3" role="status" aria-label="Loading overview">
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-6">
        {Array.from({ length: 6 }).map((_, i) => (
          <Skeleton key={i} className="h-20" />
        ))}
      </div>
      <Skeleton className="h-64" />
    </div>
  );
}

export function Overview() {
  const summary = useQuery({ queryKey: qk.dashboardSummary, queryFn: dashboardApi.summary, refetchInterval: REFETCH.live });
  const t = useTimeFormat();

  return (
    <div className="space-y-5">
      <PageHeader title="Dashboard" description="Both bots at a glance: controls, account, performance and what needs attention." />
      {summary.isLoading ? (
        <OverviewSkeleton />
      ) : summary.data ? (
        <>
          {summary.error ? <StaleNotice error={summary.error} onRetry={() => void summary.refetch()} /> : null}
          <QuickActions summary={summary.data} />
          <BotWorkspaceCards bots={summary.data.bots} />
          <AccountCards summary={summary.data} />
          <PerformanceCards perf={summary.data.performance} currency={summary.data.account.currency} />
        </>
      ) : summary.error ? (
        <ErrorState error={summary.error} onRetry={() => void summary.refetch()} />
      ) : null}

      <DashboardChartsPanel />

      {summary.data ? (
        <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
          <Section title="Active risk breakers" actions={<Link href="/risk" className="text-xs text-primary hover:underline">Risk</Link>}>
            {summary.data.active_breakers.length === 0 ? (
              <EmptyState title="No active circuit breakers" />
            ) : (
              <ul className="space-y-2">
                {summary.data.active_breakers.map((b) => (
                  <li key={b.id} className="rounded-md border border-loss/40 bg-loss/5 p-2 text-sm">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge variant="danger">{humanize(b.type)}</Badge>
                      <span className="text-xs text-muted-foreground">
                        {b.scope}
                        {b.scope_key ? `: ${b.scope_key}` : ""}
                      </span>
                      {b.critical ? <Badge variant="danger">Critical</Badge> : null}
                      <span className="ml-auto text-xs text-muted-foreground num">{t.dt(b.activated_at)}</span>
                    </div>
                    <p className="mt-1">{b.reason}</p>
                  </li>
                ))}
              </ul>
            )}
          </Section>

          <Section title="Recent executions & rejections">
            {summary.data.recent_executions.length === 0 ? (
              <EmptyState title="No recent executions" />
            ) : (
              <Table>
                <THead>
                  <TR>
                    <TH>Time</TH>
                    <TH>Bot</TH>
                    <TH>Symbol</TH>
                    <TH>Side</TH>
                    <TH>Kind</TH>
                    <TH className="text-right">Price</TH>
                    <TH className="text-right">Vol</TH>
                    <TH>Detail</TH>
                  </TR>
                </THead>
                <TBody>
                  {summary.data.recent_executions.slice(0, 6).map((e, i) => (
                    <TR key={`${e.time}-${i}`}>
                      <TD className="num text-xs">{t.dt(e.time, true)}</TD>
                      <TD>{e.bot_name ?? "—"}</TD>
                      <TD>
                        {e.cycle_id ? (
                          <Link href={`/cycles/${encodeURIComponent(e.cycle_id)}`} className="hover:underline">
                            {e.symbol}
                          </Link>
                        ) : (
                          e.symbol
                        )}
                      </TD>
                      <TD>
                        <SideLabel side={e.side} />
                      </TD>
                      <TD>
                        <span className="flex gap-1">
                          <GenericStatusBadge status={e.kind} />
                          <SimulatedTag simulated={e.simulated ?? summary.data.account.simulated} />
                        </span>
                      </TD>
                      <TD className="text-right num">{fmtPrice(e.price)}</TD>
                      <TD className="text-right num">{fmtNumber(e.volume, 2)}</TD>
                      <TD className="max-w-60 truncate text-xs text-muted-foreground" title={e.detail ?? undefined}>
                        {e.detail ?? ""}
                      </TD>
                    </TR>
                  ))}
                </TBody>
              </Table>
            )}
          </Section>

          <Section title="Recent alerts" actions={<Link href="/notifications" className="text-xs text-primary hover:underline">All</Link>}>
            {summary.data.recent_alerts.length === 0 ? (
              <EmptyState title="No recent alerts" />
            ) : (
              <ul className="divide-y divide-border/60">
                {summary.data.recent_alerts.slice(0, 5).map((n) => (
                  <li key={n.id} className="flex items-start gap-2 py-1.5 text-sm">
                    <SeverityBadge severity={n.severity} />
                    <div className="min-w-0 flex-1">
                      <p className="font-medium">{n.title}</p>
                      <p className="text-xs text-muted-foreground">{n.message}</p>
                    </div>
                    <span className="text-xs text-muted-foreground num">{t.dt(n.created_at)}</span>
                  </li>
                ))}
              </ul>
            )}
          </Section>

          <Section title="Upcoming events" actions={<Link href="/market" className="text-xs text-primary hover:underline">Calendar</Link>}>
            {summary.data.upcoming_events.length === 0 ? (
              <EmptyState title="No upcoming events" />
            ) : (
              <Table>
                <THead>
                  <TR>
                    <TH>Time</TH>
                    <TH>Ccy</TH>
                    <TH>Event</TH>
                    <TH>Impact</TH>
                    <TH>Origin</TH>
                  </TR>
                </THead>
                <TBody>
                  {summary.data.upcoming_events.slice(0, 6).map((e) => (
                    <TR key={e.id}>
                      <TD className="num text-xs">{t.dt(e.scheduled_at)}</TD>
                      <TD>{e.currency}</TD>
                      <TD className="max-w-64 truncate">{e.name}</TD>
                      <TD>
                        <GenericStatusBadge status={e.impact} />
                      </TD>
                      <TD>
                        <OriginBadge origin={e.origin} />
                      </TD>
                    </TR>
                  ))}
                </TBody>
              </Table>
            )}
          </Section>

          <Section title="System health">
            <HealthSummary checks={summary.data.health} />
          </Section>
        </div>
      ) : summary.isLoading ? (
        <LoadingBlock rows={6} />
      ) : null}
    </div>
  );
}
