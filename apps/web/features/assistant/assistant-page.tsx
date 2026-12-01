"use client";
import * as React from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Bot, Loader2, MessageSquarePlus, RotateCcw, SendHorizontal, Trash2 } from "lucide-react";
import { assistantApi } from "@/lib/api/endpoints";
import { errorMessage, isApiError } from "@/lib/api/client";
import { qk } from "@/lib/query-keys";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Select, inputClass } from "@/components/ui/input";
import { ConfirmDialog } from "@/components/common/confirm-dialog";
import { PageHeader } from "@/components/common/misc";
import { ErrorState, LoadingBlock } from "@/components/common/states";
import { useTimeFormat } from "@/hooks/use-auth";
import { cn } from "@/lib/utils";
import { MessageContent } from "./message-content";
import type { AssistantConfig, AssistantProviderSetting, ChatConversationDetail, ChatMessage } from "@/types/api";

export const MAX_MESSAGE_CHARS = 4000;
const POLL_MS = 1500;

export const SUGGESTIONS = [
  "What is going on right now?",
  "Why hasn't a bot traded today?",
  "Summarise today's P&L and risk usage.",
  "Any high-impact news in the next 24 hours?",
];

const TOOL_LABELS: Record<string, string> = {
  get_system_status: "system status",
  get_dashboard_summary: "account & P&L",
  list_bots: "bots",
  get_bot_activity: "bot activity",
  get_open_positions: "open positions",
  list_trading_cycles: "trades",
  get_cycle_details: "trade detail",
  get_risk_status: "risk status",
  list_risk_decisions: "risk decisions",
  list_circuit_breakers: "circuit breakers",
  get_economic_calendar: "news calendar",
  list_recent_logs: "activity log",
  list_notifications: "notifications",
  list_backtests: "backtests",
  get_backtest: "backtest detail",
};

const hasPending = (d: ChatConversationDetail | undefined) => !!d?.messages.some((m) => m.status === "pending");

export function AssistantPage() {
  const qc = useQueryClient();
  const [selectedId, setSelectedId] = React.useState<string | null>(null);
  const [draft, setDraft] = React.useState("");
  const [deleteId, setDeleteId] = React.useState<string | null>(null);

  const config = useQuery({ queryKey: qk.assistantConfig, queryFn: assistantApi.config });
  const conversations = useQuery({ queryKey: qk.assistantConversations, queryFn: assistantApi.conversations });
  const detail = useQuery({
    queryKey: qk.assistantConversation(selectedId ?? "none"),
    queryFn: () => assistantApi.conversation(selectedId as string),
    enabled: !!selectedId,
    refetchInterval: (q) => (hasPending(q.state.data) ? POLL_MS : false),
  });

  // A conversation deleted elsewhere (or another user's id) comes back 404: fall back to a new chat.
  const missing = isApiError(detail.error) && detail.error.status === 404;
  React.useEffect(() => {
    if (missing) setSelectedId(null);
  }, [missing]);

  // When a reply settles, refresh the sidebar ordering.
  const pending = hasPending(detail.data);
  const wasPending = React.useRef(false);
  React.useEffect(() => {
    if (wasPending.current && !pending) void qc.invalidateQueries({ queryKey: qk.assistantConversations });
    wasPending.current = pending;
  }, [pending, qc]);

  const send = useMutation({
    mutationFn: (text: string) => assistantApi.send(text, selectedId),
    onSuccess: (data) => {
      const id = data.conversation.id;
      qc.setQueryData<ChatConversationDetail>(qk.assistantConversation(id), (old) =>
        old ? { conversation: data.conversation, messages: [...old.messages, ...data.messages] } : data,
      );
      setSelectedId(id);
      setDraft("");
      void qc.invalidateQueries({ queryKey: qk.assistantConversations });
    },
  });

  const remove = useMutation({
    mutationFn: (id: string) => assistantApi.deleteConversation(id),
    onSuccess: (_d, id) => {
      if (selectedId === id) setSelectedId(null);
      qc.removeQueries({ queryKey: qk.assistantConversation(id) });
      void qc.invalidateQueries({ queryKey: qk.assistantConversations });
    },
  });

  const ready = !!config.data?.ready;
  const busy = send.isPending || pending;

  function submit(text: string) {
    const t = text.trim();
    if (!t || busy || !ready || t.length > MAX_MESSAGE_CHARS) return;
    send.reset();
    send.mutate(t);
  }

  function newChat() {
    setSelectedId(null);
    setDraft("");
    send.reset();
  }

  const messages = selectedId && !missing ? (detail.data?.messages ?? []) : [];

  return (
    <div className="flex h-[calc(100dvh-7rem)] min-h-[32rem] flex-col">
      <PageHeader
        title="Assistant"
        description="Ask about your bots, trades, risk and news. Answers come from live platform data."
        actions={config.data ? <ProviderControl config={config.data} /> : null}
      />
      {config.error ? <ErrorState error={config.error} onRetry={() => void config.refetch()} className="mb-3" /> : null}
      {config.data && !config.data.ready ? (
        <Alert variant="info" className="mb-3">
          The assistant is not available yet: {config.data.detail}.{" "}
          {config.data.can_configure ? (
            <Link href="/integrations" className="underline">
              Open Integrations
            </Link>
          ) : (
            "Ask an administrator to set up an AI provider."
          )}
        </Alert>
      ) : null}

      <div className="grid min-h-0 flex-1 gap-3 lg:grid-cols-[15rem_minmax(0,1fr)]">
        <Card className="flex max-h-48 min-h-0 flex-col lg:max-h-none">
          <div className="flex items-center justify-between gap-2 border-b border-border px-3 py-2">
            <h2 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Conversations</h2>
            <Button size="xs" variant="outline" onClick={newChat} aria-label="New conversation">
              <MessageSquarePlus />
              New
            </Button>
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto p-1.5">
            {conversations.isLoading ? (
              <LoadingBlock rows={3} />
            ) : conversations.error ? (
              <ErrorState error={conversations.error} onRetry={() => void conversations.refetch()} />
            ) : conversations.data?.length ? (
              <ul className="space-y-0.5" aria-label="Conversations">
                {conversations.data.map((c) => (
                  <li key={c.id} className="group flex items-center gap-1">
                    <button
                      type="button"
                      onClick={() => {
                        setSelectedId(c.id);
                        send.reset();
                      }}
                      aria-current={c.id === selectedId ? "true" : undefined}
                      className={cn(
                        "min-w-0 flex-1 truncate rounded-md px-2 py-1.5 text-left text-sm text-muted-foreground hover:bg-muted hover:text-foreground",
                        c.id === selectedId && "bg-muted text-foreground",
                      )}
                      title={c.title}
                    >
                      {c.title}
                    </button>
                    <Button
                      size="xs"
                      variant="ghost"
                      className="opacity-60 group-hover:opacity-100"
                      aria-label={`Delete conversation ${c.title}`}
                      onClick={() => setDeleteId(c.id)}
                    >
                      <Trash2 />
                    </Button>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="px-2 py-3 text-xs text-muted-foreground">No conversations yet.</p>
            )}
          </div>
        </Card>

        <Card className="flex min-h-0 flex-col">
          <MessageList
            messages={messages}
            loading={!!selectedId && detail.isLoading}
            error={selectedId && !missing ? detail.error : null}
            onRetryLoad={() => void detail.refetch()}
            onAskAgain={submit}
            canAsk={ready && !busy}
            onSuggestion={submit}
            suggestionsEnabled={ready && !busy}
          />
          <Composer
            value={draft}
            onChange={setDraft}
            onSubmit={() => submit(draft)}
            disabled={!ready}
            busy={busy}
            error={send.error}
            label={config.data?.label}
          />
        </Card>
      </div>

      <ConfirmDialog
        open={deleteId !== null}
        onOpenChange={(o) => !o && setDeleteId(null)}
        title="Delete conversation?"
        description="The conversation and its messages are removed permanently."
        confirmLabel="Delete"
        destructive
        onConfirm={async () => {
          if (deleteId) await remove.mutateAsync(deleteId);
          setDeleteId(null);
        }}
      />
    </div>
  );
}

function ProviderControl({ config }: { config: AssistantConfig }) {
  const qc = useQueryClient();
  const m = useMutation({
    mutationFn: (p: AssistantProviderSetting) => assistantApi.setProvider(p),
    onSuccess: (data) => qc.setQueryData(qk.assistantConfig, data),
  });
  const active = config.active_provider
    ? `${config.providers.find((p) => p.key === config.active_provider)?.name ?? config.active_provider} · ${config.model}`
    : "not configured";
  if (!config.can_configure) {
    return <span className="text-xs text-muted-foreground">Using {active}</span>;
  }
  return (
    <div className="flex flex-col items-end gap-1">
      <label className="flex items-center gap-2 text-xs text-muted-foreground">
        AI provider
        <Select
          aria-label="AI provider"
          className="h-8 w-auto text-xs"
          value={config.provider_setting}
          disabled={m.isPending}
          onChange={(e) => m.mutate(e.target.value as AssistantProviderSetting)}
        >
          <option value="auto">Auto (first connected)</option>
          {config.providers.map((p) => (
            <option key={p.key} value={p.key}>
              {p.name}
              {p.connected ? "" : " (not connected)"}
            </option>
          ))}
        </Select>
      </label>
      <span className="text-[11px] text-muted-foreground">{m.error ? errorMessage(m.error) : `Using ${active}`}</span>
    </div>
  );
}

function MessageList({
  messages,
  loading,
  error,
  onRetryLoad,
  onAskAgain,
  canAsk,
  onSuggestion,
  suggestionsEnabled,
}: {
  messages: ChatMessage[];
  loading: boolean;
  error: unknown;
  onRetryLoad: () => void;
  onAskAgain: (text: string) => void;
  canAsk: boolean;
  onSuggestion: (text: string) => void;
  suggestionsEnabled: boolean;
}) {
  const scroller = React.useRef<HTMLDivElement>(null);
  const last = messages[messages.length - 1];
  React.useEffect(() => {
    const el = scroller.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messages.length, last?.status]);

  return (
    <div ref={scroller} className="min-h-0 flex-1 space-y-3 overflow-y-auto p-3" aria-live="polite">
      {loading ? (
        <LoadingBlock rows={4} />
      ) : error ? (
        <ErrorState error={error} onRetry={onRetryLoad} />
      ) : messages.length === 0 ? (
        <div className="flex h-full flex-col items-center justify-center gap-3 text-center">
          <Bot className="size-8 text-muted-foreground" aria-hidden="true" />
          <p className="text-sm text-muted-foreground">Ask anything about what is happening on the platform.</p>
          <div className="flex max-w-xl flex-wrap justify-center gap-2">
            {SUGGESTIONS.map((s) => (
              <Button key={s} size="sm" variant="outline" disabled={!suggestionsEnabled} onClick={() => onSuggestion(s)}>
                {s}
              </Button>
            ))}
          </div>
        </div>
      ) : (
        messages.map((m, i) => (
          <MessageBubble
            key={m.id}
            message={m}
            question={m.role === "assistant" && messages[i - 1]?.role === "user" ? messages[i - 1].content : null}
            onAskAgain={onAskAgain}
            canAsk={canAsk}
            isLast={i === messages.length - 1}
          />
        ))
      )}
    </div>
  );
}

function MessageBubble({
  message: m,
  question,
  onAskAgain,
  canAsk,
  isLast,
}: {
  message: ChatMessage;
  question: string | null;
  onAskAgain: (text: string) => void;
  canAsk: boolean;
  isLast: boolean;
}) {
  const t = useTimeFormat();
  if (m.role === "user") {
    return (
      <div className="flex justify-end">
        <div className="max-w-[85%] whitespace-pre-wrap rounded-lg bg-primary px-3 py-2 text-sm text-primary-foreground wrap-anywhere">
          {m.content}
        </div>
      </div>
    );
  }
  if (m.status === "pending") {
    return (
      <div className="flex items-center gap-2 text-sm text-muted-foreground" role="status">
        <Loader2 className="size-4 animate-spin" aria-hidden="true" />
        Looking at your data…
      </div>
    );
  }
  if (m.status === "error") {
    return (
      <div className="max-w-[85%] rounded-lg border border-loss/40 bg-loss/5 px-3 py-2 text-sm">
        <p className="flex items-start gap-2 text-loss">
          <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          <span>{m.content || "The reply failed."}</span>
        </p>
        {question && isLast ? (
          <Button size="xs" variant="outline" className="mt-2" disabled={!canAsk} onClick={() => onAskAgain(question)}>
            <RotateCcw />
            Ask again
          </Button>
        ) : null}
      </div>
    );
  }
  const tools = Array.from(new Set(m.tools_used.map((n) => TOOL_LABELS[n] ?? n)));
  return (
    <div className="max-w-[92%] rounded-lg border border-border bg-surface-2 px-3 py-2">
      <MessageContent text={m.content} />
      <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
        {tools.length ? (
          <>
            <span>Looked up:</span>
            {tools.map((x) => (
              <Badge key={x} variant="muted" className="normal-case tracking-normal">
                {x}
              </Badge>
            ))}
            <span aria-hidden="true">·</span>
          </>
        ) : null}
        <span>
          {[m.provider, m.model].filter(Boolean).join(" / ")}
          {m.completed_at ? ` · ${t.dt(m.completed_at)}` : ""}
        </span>
      </div>
    </div>
  );
}

function Composer({
  value,
  onChange,
  onSubmit,
  disabled,
  busy,
  error,
  label,
}: {
  value: string;
  onChange: (v: string) => void;
  onSubmit: () => void;
  disabled: boolean;
  busy: boolean;
  error: unknown;
  label?: string;
}) {
  const tooLong = value.length > MAX_MESSAGE_CHARS;
  const canSend = !disabled && !busy && !!value.trim() && !tooLong;
  return (
    <div className="border-t border-border p-3">
      {error ? (
        <Alert variant="danger" className="mb-2">
          {errorMessage(error)}
        </Alert>
      ) : null}
      <form
        className="flex items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (canSend) onSubmit();
        }}
      >
        <textarea
          aria-label="Message"
          className={cn(inputClass, "h-auto max-h-40 min-h-10 resize-y py-2")}
          rows={2}
          placeholder={disabled ? "The assistant is not configured" : "Ask a question… (Enter to send, Shift+Enter for a new line)"}
          value={value}
          disabled={disabled}
          aria-invalid={tooLong || undefined}
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              if (canSend) onSubmit();
            }
          }}
        />
        <Button type="submit" disabled={!canSend} aria-label="Send message">
          {busy ? <Loader2 className="animate-spin" /> : <SendHorizontal />}
          Send
        </Button>
      </form>
      <div className="mt-1 flex justify-between gap-2 text-[11px] text-muted-foreground">
        <span>{label}</span>
        {value.length > MAX_MESSAGE_CHARS * 0.8 ? (
          <span className={cn(tooLong && "text-loss")}>
            {value.length}/{MAX_MESSAGE_CHARS}
          </span>
        ) : null}
      </div>
    </div>
  );
}
