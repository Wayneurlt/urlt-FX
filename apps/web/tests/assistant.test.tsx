import { describe, expect, it } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { AssistantPage } from "@/features/assistant/assistant-page";
import { MessageContent, parseBlocks } from "@/features/assistant/message-content";
import type { AssistantConfig, ChatConversationDetail, ChatMessage } from "@/types/api";
import { json, mockFetch, renderWithProviders } from "./utils";

const readyConfig: AssistantConfig = {
  provider_setting: "auto",
  active_provider: "anthropic",
  model: "claude-opus-5-5",
  ready: true,
  detail: "",
  providers: [
    { key: "anthropic", name: "Anthropic Claude", connected: true, model: "claude-opus-5-5" },
    { key: "openai", name: "OpenAI", connected: false, model: null },
  ],
  can_configure: true,
  label: "AI assistant - may be wrong.",
};

const conv = { id: "c1", title: "What is going on?", created_at: "2026-11-30T10:00:00Z", updated_at: "2026-11-30T10:00:00Z" };

function msg(over: Partial<ChatMessage>): ChatMessage {
  return {
    id: "m",
    conversation_id: "c1",
    role: "user",
    content: "",
    status: "complete",
    provider: null,
    model: null,
    tools_used: [],
    error: null,
    created_at: "2026-11-30T10:00:00Z",
    completed_at: null,
    ...over,
  };
}

const question = msg({ id: "q1", content: "What is going on?" });
const pendingReply = msg({ id: "r1", role: "assistant", status: "pending" });
const doneReply = msg({
  id: "r1",
  role: "assistant",
  content: "All bots are **running**.\n\n- No open positions",
  provider: "anthropic",
  model: "claude-opus-5-5",
  tools_used: ["get_system_status", "list_bots", "list_bots"],
  completed_at: "2026-11-30T10:00:05Z",
});

describe("Assistant", () => {
  it("explains when no AI provider is configured and disables the input", async () => {
    mockFetch({
      "GET /assistant/config": { ...readyConfig, ready: false, active_provider: null, model: null, detail: "no AI provider is enabled" },
      "GET /assistant/conversations": [],
    });
    renderWithProviders(<AssistantPage />);
    expect(await screen.findByText(/no AI provider is enabled/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open Integrations" })).toHaveAttribute("href", "/integrations");
    expect(screen.getByLabelText("Message")).toBeDisabled();
    expect(screen.getByRole("button", { name: "Send message" })).toBeDisabled();
  });

  it("sends a question with Enter and shows the reply once it is ready", async () => {
    let polls = 0;
    const { calls } = mockFetch({
      "GET /assistant/config": readyConfig,
      "GET /assistant/conversations": () => json(calls.some((c) => c.method === "POST") ? [conv] : []),
      "POST /assistant/messages": { conversation: conv, messages: [question, pendingReply] },
      "GET /assistant/conversations/c1": () => {
        polls += 1;
        const d: ChatConversationDetail = { conversation: conv, messages: [question, polls > 1 ? doneReply : pendingReply] };
        return json(d);
      },
    });
    renderWithProviders(<AssistantPage />);
    const box = await screen.findByLabelText("Message");
    await waitFor(() => expect(box).toBeEnabled());
    await userEvent.type(box, "What is going on?{Enter}");

    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    expect(calls.find((c) => c.method === "POST")!.body).toEqual({ content: "What is going on?", conversation_id: null });
    expect(await screen.findByText("Looking at your data…")).toBeInTheDocument();
    expect((box as HTMLTextAreaElement).value).toBe("");

    expect(await screen.findByText("running", {}, { timeout: 4000 })).toBeInTheDocument();
    expect(screen.getByText("running").tagName).toBe("STRONG");
    expect(screen.getByText("No open positions").tagName).toBe("LI");
    expect(screen.getByText("system status")).toBeInTheDocument();
    expect(screen.getAllByText("bots")).toHaveLength(1); // duplicate tool calls are shown once
    expect(screen.queryByText("Looking at your data…")).not.toBeInTheDocument();
  });

  it("offers to ask again after a failed reply", async () => {
    const failed = msg({ id: "r1", role: "assistant", status: "error", content: "Anthropic rate limit reached.", error: "provider_error" });
    const { calls } = mockFetch({
      "GET /assistant/config": readyConfig,
      "GET /assistant/conversations": [conv],
      "GET /assistant/conversations/c1": { conversation: conv, messages: [question, failed] },
      "POST /assistant/messages": { conversation: conv, messages: [msg({ id: "q2", content: question.content }), msg({ id: "r2", role: "assistant", status: "pending" })] },
    });
    renderWithProviders(<AssistantPage />);
    await userEvent.click(await screen.findByRole("button", { name: "What is going on?" }));
    expect(await screen.findByText("Anthropic rate limit reached.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Ask again" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    expect(calls.find((c) => c.method === "POST")!.body).toEqual({ content: "What is going on?", conversation_id: "c1" });
  });

  it("shows a busy error from the server without losing the draft", async () => {
    mockFetch({
      "GET /assistant/config": readyConfig,
      "GET /assistant/conversations": [],
      "POST /assistant/messages": () =>
        json({ error: { code: "assistant_busy", message: "the assistant is still answering the previous message", details: null } }, 409),
    });
    renderWithProviders(<AssistantPage />);
    const box = await screen.findByLabelText("Message");
    await waitFor(() => expect(box).toBeEnabled());
    await userEvent.type(box, "hello");
    await userEvent.click(screen.getByRole("button", { name: "Send message" }));
    expect(await screen.findByText("the assistant is still answering the previous message")).toBeInTheDocument();
    expect((box as HTMLTextAreaElement).value).toBe("hello");
  });

  it("lets an admin switch the provider", async () => {
    const { calls } = mockFetch({
      "GET /assistant/config": readyConfig,
      "GET /assistant/conversations": [],
      "PUT /assistant/config": { ...readyConfig, provider_setting: "openai", ready: false },
    });
    renderWithProviders(<AssistantPage />);
    await userEvent.selectOptions(await screen.findByLabelText("AI provider"), "openai");
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    expect(calls.find((c) => c.method === "PUT")!.body).toEqual({ provider: "openai" });
  });

  it("shows viewers the provider in use without a selector", async () => {
    mockFetch({ "GET /assistant/config": { ...readyConfig, can_configure: false }, "GET /assistant/conversations": [] });
    renderWithProviders(<AssistantPage />, { user: { id: 2, username: "v", role: "viewer", timezone: "UTC" } });
    expect(await screen.findByText("Using Anthropic Claude · claude-opus-5-5")).toBeInTheDocument();
    expect(screen.queryByLabelText("AI provider")).not.toBeInTheDocument();
  });

  it("deletes a conversation after confirmation", async () => {
    const { calls } = mockFetch({
      "GET /assistant/config": readyConfig,
      "GET /assistant/conversations": () => json(calls.some((c) => c.method === "DELETE") ? [] : [conv]),
      "DELETE /assistant/conversations/c1": { deleted: true },
    });
    renderWithProviders(<AssistantPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Delete conversation What is going on?" }));
    await userEvent.click(await screen.findByRole("button", { name: "Delete" }));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE")).toBe(true));
    expect(await screen.findByText("No conversations yet.")).toBeInTheDocument();
  });
});

describe("MessageContent", () => {
  it("parses lists, headings and code blocks", () => {
    expect(parseBlocks("# Title\nIntro line\n\n- a\n- b\n1. one\n2. two\n```\nx = 1\n```")).toEqual([
      { kind: "heading", text: "Title" },
      { kind: "p", text: "Intro line" },
      { kind: "ul", items: ["a", "b"] },
      { kind: "ol", items: ["one", "two"] },
      { kind: "code", text: "x = 1" },
    ]);
  });

  it("never renders model output as HTML", () => {
    const { container } = render(<MessageContent text={'<img src=x onerror="alert(1)"> **bold** `code`'} />);
    expect(container.querySelector("img")).toBeNull();
    expect(container.textContent).toContain('<img src=x onerror="alert(1)">');
    expect(screen.getByText("bold").tagName).toBe("STRONG");
    expect(screen.getByText("code").tagName).toBe("CODE");
  });
});
