import { describe, expect, it } from "vitest";
import { useChatStore } from "./useChatStore";

describe("useChatStore", () => {
  it("forgets the previous answer's stream ID when a new answer starts", () => {
    useChatStore.getState().setLastSeenStreamId("9000-0");

    useChatStore.getState().startStreaming("next-answer");

    expect(useChatStore.getState().lastSeenStreamId).toBe("0");
  });
});
