// @vitest-environment jsdom
/**
 * Reconnect behaviour of useWebSocket, tested against a fake server that
 * follows the backend protocol: every event carries its Redis stream ID, and a
 * "reconnect" replays only the entries after `last_seen_id`.
 */
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useWebSocket } from "./useWebSocket";
import { useChatStore } from "@/stores/useChatStore";
import { useSettingsStore } from "@/stores/useSettingsStore";

class FakeSocket {
  static OPEN = 1;
  static instances: FakeSocket[] = [];
  readyState = 0;
  sent: Record<string, unknown>[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((e: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  onerror: (() => void) | null = null;

  constructor() {
    FakeSocket.instances.push(this);
  }
  send(raw: string) {
    this.sent.push(JSON.parse(raw));
  }
  close() {
    this.readyState = 3;
    this.onclose?.();
  }
  open() {
    this.readyState = FakeSocket.OPEN;
    this.onopen?.();
  }
  deliver(...events: object[]) {
    for (const e of events) this.onmessage?.({ data: JSON.stringify(e) });
  }
}

const ids = { session_id: "s1", message_id: "m1" };
const stream = [
  { type: "status", data: { status: "thinking" }, _stream_id: "1000-0", ...ids },
  { type: "token", data: "The ", idx: 0, _stream_id: "2000-0", ...ids },
  { type: "token", data: "Self ", idx: 1, _stream_id: "3000-0", ...ids },
  { type: "token", data: "is ", idx: 2, _stream_id: "4000-0", ...ids },
  { type: "token", data: "Brahman", idx: 3, _stream_id: "5000-0", ...ids },
  { type: "complete", data: { token_count: 4 }, _stream_id: "6000-0", ...ids },
];

/** What the server replays for a reconnect. IDs here are equal-width. */
const after = (lastSeen: unknown) =>
  stream.filter((e) => lastSeen === "0" || e._stream_id > String(lastSeen));

const latest = () => FakeSocket.instances[FakeSocket.instances.length - 1];
const answer = () =>
  useChatStore.getState().messages.find((m) => m.role === "assistant");

/** Drop the connection, let the backoff timer fire, and accept the new socket. */
function dropAndReconnect() {
  act(() => latest().close());
  act(() => {
    vi.advanceTimersByTime(30_000);
  });
  act(() => latest().open());
  return latest().sent[0];
}

function startQuery() {
  const hook = renderHook(() => useWebSocket({ sessionId: "s1" }));
  act(() => latest().open());
  act(() =>
    hook.result.current.sendQuery({
      query: "What is the Self?",
      settings: useSettingsStore.getState().settings,
      messageId: "local-1",
    })
  );
  return hook;
}

describe("useWebSocket reconnect", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.stubGlobal("WebSocket", FakeSocket);
    FakeSocket.instances = [];
    useChatStore.getState().reset();
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("shows the answer once when the connection drops mid-answer", () => {
    startQuery();
    act(() => latest().deliver(...stream.slice(0, 3)));

    const reconnect = dropAndReconnect();
    act(() => latest().deliver(...after(reconnect.last_seen_id)));

    expect(answer()?.content).toBe("The Self is Brahman");
    expect(answer()?.status).toBe("complete");
    expect(reconnect).toMatchObject({
      type: "reconnect",
      message_id: "m1",
      last_seen_id: "3000-0",
    });
  });

  it("resumes from the newest ID after a second drop", () => {
    startQuery();
    act(() => latest().deliver(...stream.slice(0, 3)));
    const first = dropAndReconnect();
    act(() => latest().deliver(...after(first.last_seen_id).slice(0, 1)));

    const second = dropAndReconnect();
    expect(second.last_seen_id).toBe("4000-0");
    act(() => latest().deliver(...after(second.last_seen_id)));

    expect(answer()?.content).toBe("The Self is Brahman");
  });

  it("tracks the ID of events that are not tokens", () => {
    startQuery();
    act(() => latest().deliver(stream[0]));

    expect(dropAndReconnect().last_seen_id).toBe("1000-0");
  });
});
