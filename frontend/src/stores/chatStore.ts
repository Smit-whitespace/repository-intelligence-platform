import { create } from "zustand";
import type { AnswerCitations } from "@/types/api";

export type ChatRole = "user" | "assistant";

export type ChatMessage = {
  id: string;
  role: ChatRole;
  content: string;
  /** One-line index notice shown above this answer. */
  note?: string;
  /** The project the answer was asked in; its citations open files there, whatever is active later. */
  rootDirectory?: string | null;
  /** How the answer's claims were checked; absent until the `citations` event. */
  citations?: AnswerCitations;
  /** The stream ended normally. Without `citations` that means the check itself failed. */
  completed?: boolean;
};

type ChatState = {
  messages: ChatMessage[];
  isStreaming: boolean;
  addUserMessage: (content: string) => void;
  startAssistantMessage: (rootDirectory: string | null) => string;
  appendAssistantChunk: (id: string, content: string) => void;
  setAssistantNote: (id: string, note: string) => void;
  setAssistantCitations: (id: string, citations: AnswerCitations) => void;
  completeAssistantMessage: (id: string) => void;
  finishStreaming: () => void;
  clearConversation: () => void;
};

function messageId() {
  return crypto.randomUUID();
}

export const useChatStore = create<ChatState>((set) => ({
  messages: [],
  isStreaming: false,
  addUserMessage: (content) =>
    set((state) => ({
      messages: [
        ...state.messages,
        {
          id: messageId(),
          role: "user",
          content,
        },
      ],
    })),
  startAssistantMessage: (rootDirectory) => {
    const id = messageId();

    set((state) => ({
      isStreaming: true,
      messages: [
        ...state.messages,
        {
          id,
          role: "assistant",
          content: "",
          rootDirectory,
        },
      ],
    }));

    return id;
  },
  appendAssistantChunk: (id, content) =>
    set((state) => ({
      messages: state.messages.map((message) =>
        message.id === id
          ? {
              ...message,
              content: `${message.content}${content}`,
            }
          : message,
      ),
    })),
  setAssistantNote: (id, note) =>
    set((state) => ({
      messages: state.messages.map((message) =>
        message.id === id ? { ...message, note } : message,
      ),
    })),
  setAssistantCitations: (id, citations) =>
    set((state) => ({
      messages: state.messages.map((message) =>
        message.id === id ? { ...message, citations } : message,
      ),
    })),
  completeAssistantMessage: (id) =>
    set((state) => ({
      messages: state.messages.map((message) =>
        message.id === id ? { ...message, completed: true } : message,
      ),
    })),
  finishStreaming: () =>
    set({
      isStreaming: false,
    }),
  clearConversation: () =>
    set({
      messages: [],
      isStreaming: false,
    }),
}));
