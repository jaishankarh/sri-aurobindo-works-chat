// @vitest-environment jsdom
import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { useWebSocket } from "@/hooks/useWebSocket";
import { useChatStore } from "@/stores/useChatStore";
import type { UserSettings } from "@/types";

class FakeWebSocket {
  static OPEN = 1;
  static instances: FakeWebSocket[] = [];
  readyState = 0;
  sent: Record<string, string>[] = [];
  onopen?: () => void;
  onmessage?: (e: { data: string }) => void;
  onclose?: () => void;

  constructor() {
    FakeWebSocket.instances.push(this);
  }
  send(raw: string) {
    this.sent.push(JSON.parse(raw));
  }
  close() {
    this.readyState = 3;
    this.onclose?.();
  }
  open() {
    this.readyState = FakeWebSocket.OPEN;
    this.onopen?.();
  }
  receive(event: object) {
    this.onmessage?.({ data: JSON.stringify(event) });
  }
}

const settings = {} as UserSettings;
const latest = () => FakeWebSocket.instances[FakeWebSocket.instances.length - 1];
const token = (data: string, streamId: string) => ({
  type: "token",
  data,
  message_id: "server-msg",
  _stream_id: streamId,
});

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal("WebSocket", FakeWebSocket);
  FakeWebSocket.instances = [];
  useChatStore.getState().reset();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

test("reconnect resumes from the last stream ID received, not a stale one", () => {
  const { result } = renderHook(() => useWebSocket({ sessionId: "s1" }));
  act(() => latest().open());
  act(() => result.current.sendQuery({ query: "q", settings, messageId: "m1" }));
  act(() => latest().receive(token("The ", "1000-0")));
  act(() => latest().receive(token("Self ", "2000-0")));

  act(() => latest().close());
  act(() => vi.advanceTimersByTime(1000));
  act(() => latest().open());

  expect(latest().sent[0]).toMatchObject({ type: "reconnect", last_seen_id: "2000-0" });
});

test("a new message does not inherit the previous message's stream position", () => {
  const { result } = renderHook(() => useWebSocket({ sessionId: "s1" }));
  act(() => latest().open());
  act(() => result.current.sendQuery({ query: "q", settings, messageId: "m1" }));
  act(() => latest().receive(token("done", "9000-0")));

  act(() => result.current.sendQuery({ query: "q2", settings, messageId: "m2" }));

  expect(useChatStore.getState().lastSeenStreamId).toBe("0");
});
