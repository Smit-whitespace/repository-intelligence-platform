import { describe, expect, it, vi } from "vitest";
import { useChatStore } from "./chatStore";

describe("chatStore", () => {
  it("tracks user and streaming assistant messages", () => {
    vi.stubGlobal("crypto", {
      randomUUID: vi
        .fn()
        .mockReturnValueOnce("user-1")
        .mockReturnValueOnce("assistant-1"),
    });
    useChatStore.getState().clearConversation();

    useChatStore.getState().addUserMessage("Explain the repository");
    const assistantId = useChatStore.getState().startAssistantMessage("A:/repo");
    useChatStore.getState().appendAssistantChunk(assistantId, "Hello");
    useChatStore.getState().appendAssistantChunk(assistantId, " world");

    expect(useChatStore.getState().messages).toEqual([
      {
        id: "user-1",
        role: "user",
        content: "Explain the repository",
      },
      {
        id: "assistant-1",
        role: "assistant",
        content: "Hello world",
        rootDirectory: "A:/repo",
      },
    ]);
    expect(useChatStore.getState().isStreaming).toBe(true);

    useChatStore.getState().finishStreaming();

    expect(useChatStore.getState().isStreaming).toBe(false);
    vi.unstubAllGlobals();
  });
});

describe("chatStore citations", () => {
  it("keeps the citations and the finished flag on the answer they belong to", () => {
    useChatStore.setState({ messages: [], isStreaming: false });
    const first = useChatStore.getState().startAssistantMessage("A:/one");
    const second = useChatStore.getState().startAssistantMessage("A:/two");
    const citations = { claims: [], excerpts: {}, shown: [] };

    useChatStore.getState().setAssistantCitations(first, citations);
    useChatStore.getState().completeAssistantMessage(second);

    const [a, b] = useChatStore.getState().messages;
    expect(a).toMatchObject({ rootDirectory: "A:/one", citations });
    expect(a.completed).toBeUndefined();
    expect(b).toMatchObject({ rootDirectory: "A:/two", completed: true });
    expect(b.citations).toBeUndefined();
  });
});
