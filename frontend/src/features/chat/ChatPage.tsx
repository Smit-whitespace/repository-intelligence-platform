import { useQueryClient } from "@tanstack/react-query";
import { Copy, Send, Square, Trash2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { ApiErrorState } from "@/components/common/ApiErrorState";
import { EmptyState } from "@/components/common/EmptyState";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { PageHeader } from "@/components/ui/PageHeader";
import { queryKeys, useActiveModel } from "@/lib/api/queries";
import { createSseClient } from "@/lib/sse/sseClient";
import { cn } from "@/lib/utils/cn";
import { formatCount } from "@/lib/utils/format";
import { useProjectStore } from "@/stores/projectStore";
import { useChatStore, type ChatMessage } from "@/stores/chatStore";
import { useUiStore } from "@/stores/uiStore";
import type { AnswerCitations, CitedExcerpt } from "@/types/api";
import { RangeButton } from "./CitationMarks";
import { withPaths } from "./citations";
import { MarkdownMessage } from "./MarkdownMessage";

type StreamClient = ReturnType<typeof createSseClient>;

export function ChatPage() {
  const queryClient = useQueryClient();
  const activeProject = useProjectStore((state) => state.activeProject);
  const activeModel = useActiveModel();
  const messages = useChatStore((state) => state.messages);
  const isStreaming = useChatStore((state) => state.isStreaming);
  const addUserMessage = useChatStore((state) => state.addUserMessage);
  const startAssistantMessage = useChatStore((state) => state.startAssistantMessage);
  const appendAssistantChunk = useChatStore((state) => state.appendAssistantChunk);
  const setAssistantNote = useChatStore((state) => state.setAssistantNote);
  const setAssistantCitations = useChatStore((state) => state.setAssistantCitations);
  const completeAssistantMessage = useChatStore((state) => state.completeAssistantMessage);
  const finishStreaming = useChatStore((state) => state.finishStreaming);
  const clearConversation = useChatStore((state) => state.clearConversation);
  const [query, setQuery] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [indexProgress, setIndexProgress] = useState<number | null>(null);
  const streamRef = useRef<StreamClient | null>(null);
  const hadContentRef = useRef(false);
  // The project whose index this stream reported updating, if any.
  const indexedRootRef = useRef<string | null>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    listRef.current?.scrollTo({
      top: listRef.current.scrollHeight,
      behavior: "smooth",
    });
  }, [messages]);

  // Leaving the page ends an answer in progress. A closed stream fires neither
  // onError nor onDone, so without this the store would stay "streaming" for the
  // next visit. A cleanup with no stream (React StrictMode runs one at mount) does nothing.
  useEffect(
    () => () => {
      if (streamRef.current) {
        streamRef.current.close();
        streamRef.current = null;
        finishStreaming();
      }
    },
    [finishStreaming],
  );

  // After a stream that updated the index, the Dashboard's index state
  // is out of date.
  function refreshIndexStatus() {
    const rootDirectory = indexedRootRef.current;

    indexedRootRef.current = null;

    if (rootDirectory) {
      void queryClient.invalidateQueries({
        queryKey: queryKeys.indexStatus(rootDirectory),
      });
    }
  }

  function stopStreaming() {
    streamRef.current?.close();
    streamRef.current = null;
    finishStreaming();
    refreshIndexStatus();
  }

  function sendMessage() {
    const trimmedQuery = query.trim();

    if (!trimmedQuery || isStreaming) {
      return;
    }

    setError(null);
    setIndexProgress(null);
    setQuery("");
    hadContentRef.current = false;
    indexedRootRef.current = null;
    addUserMessage(trimmedQuery);
    const rootDirectory = activeProject?.root_directory ?? null;
    const assistantId = startAssistantMessage(rootDirectory);

    const params: Record<string, string> = {
      query: trimmedQuery,
    };

    if (rootDirectory) {
      params.root_directory = rootDirectory;
    }

    streamRef.current = createSseClient(
      `/chat/stream?${new URLSearchParams(params).toString()}`,
      {
        onEvent: (event, data) => {
          const payload = parseJson(data);

          if (event === "index-progress") {
            setIndexProgress(Number(payload?.files ?? 0));
          } else if (event === "index") {
            setIndexProgress(null);
            indexedRootRef.current = rootDirectory;

            if (typeof payload?.note === "string" && payload.note) {
              setAssistantNote(assistantId, payload.note);
            }
          } else if (event === "citations") {
            const citations = asCitations(payload);

            if (citations) {
              setAssistantCitations(assistantId, citations);
            }
          } else if (event === "error") {
            streamRef.current?.close();
            streamRef.current = null;
            setIndexProgress(null);
            finishStreaming();
            refreshIndexStatus();
            setError(
              typeof payload?.detail === "string" && payload.detail
                ? payload.detail
                : "Chat stream failed before a response was received.",
            );
          }
        },
        onMessage: (message) => {
          hadContentRef.current = true;
          setIndexProgress(null);
          appendAssistantChunk(assistantId, message);
        },
        onDone: () => {
          streamRef.current = null;
          // The server ended the stream normally: an answer without citations now
          // means the check failed, not that the answer was cut off.
          completeAssistantMessage(assistantId);
          setIndexProgress(null);
          finishStreaming();
          refreshIndexStatus();

          if (!hadContentRef.current) {
            setError("The model returned an empty response.");
          }
        },
        onError: () => {
          streamRef.current?.close();
          streamRef.current = null;
          setIndexProgress(null);
          finishStreaming();
          refreshIndexStatus();

          if (!hadContentRef.current) {
            setError("Chat stream failed before a response was received.");
          }
        },
      },
    );
  }

  function handleKeyDown(event: React.KeyboardEvent) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      sendMessage();
    }
  }

  return (
    <section className="animate-fade-in flex h-full flex-col">
      <PageHeader
        title="Chat"
        description="Repository-aware conversation."
        actions={
          <>
            <Badge>{activeModel.data?.active_model ?? "loading"}</Badge>
            {messages.length > 0 ? (
              <Button
                variant="ghost"
                size="icon"
                aria-label="Clear conversation"
                onClick={() => {
                  clearConversation();
                  setError(null);
                }}
                disabled={isStreaming}
              >
                <Trash2 className="h-3.5 w-3.5" />
              </Button>
            ) : null}
          </>
        }
      />

      {activeModel.isError ? <ApiErrorState error={activeModel.error} /> : null}

      <div ref={listRef} className="mt-6 flex-1 overflow-y-auto">
        {messages.length ? (
          <div className="max-w-[72ch] space-y-8">
            {messages.map((message) => (
              <MessageBlock
                key={message.id}
                message={message}
                streaming={isStreaming && message.id === messages[messages.length - 1]?.id}
              />
            ))}
            {isStreaming && indexProgress !== null ? (
              <p className="text-xs text-muted-foreground">
                {`Updating index (${formatCount(indexProgress, "file")})…`}
              </p>
            ) : null}
            {isStreaming ? (
              <div className="flex items-center gap-2">
                <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-accent" />
                <span className="text-xs text-muted-foreground">Generating response</span>
              </div>
            ) : null}
          </div>
        ) : (
          <EmptyState
            title="Ask a repository question"
            description="Type a question about your open repository. RIP will retrieve relevant context and generate an answer."
            className="min-h-48"
          />
        )}
      </div>

      {error ? (
        <div className="mt-4 rounded-[var(--radius-sm)] border border-danger/30 bg-danger/10 px-4 py-3 text-sm text-danger">
          {error}
        </div>
      ) : null}

      <form
        className="mt-4"
        onSubmit={(event) => {
          event.preventDefault();
          sendMessage();
        }}
      >
        <label className="sr-only" htmlFor="chatQuery">
          Chat query
        </label>
        <div className="relative rounded-[var(--radius)] border border-border-strong bg-surface transition focus-within:border-accent focus-within:ring-2 focus-within:ring-focus">
          <textarea
            ref={inputRef}
            id="chatQuery"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            onKeyDown={handleKeyDown}
            placeholder="Ask a question about your repository..."
            rows={3}
            className="min-h-[52px] w-full resize-none bg-transparent px-4 py-3.5 pr-14 font-sans text-sm text-foreground placeholder:text-muted-foreground outline-none"
          />
          <div className="absolute bottom-2 right-2 flex items-center gap-1">
            {isStreaming ? (
              <Button
                variant="secondary"
                size="icon"
                aria-label="Stop generating"
                onClick={stopStreaming}
              >
                <Square className="h-3.5 w-3.5" />
              </Button>
            ) : (
              <Button
                type="submit"
                variant="primary"
                size="icon"
                aria-label="Send message"
                disabled={!query.trim()}
              >
                <Send className="h-3.5 w-3.5" />
              </Button>
            )}
          </div>
        </div>
        <p className="mt-2 text-xs text-muted-foreground">
          Press Enter to send, Shift+Enter for new line
        </p>
      </form>
    </section>
  );
}

function parseJson(data: string): Record<string, unknown> | null {
  try {
    const value: unknown = JSON.parse(data);

    return value !== null && typeof value === "object"
      ? (value as Record<string, unknown>)
      : null;
  } catch {
    return null;
  }
}

/** The event payload as citations, or null when it is not the shape the backend sends. */
function asCitations(payload: Record<string, unknown> | null): AnswerCitations | null {
  if (!payload || !Array.isArray(payload.claims)) {
    return null;
  }

  const excerpts = payload.excerpts;

  return {
    claims: payload.claims as AnswerCitations["claims"],
    excerpts:
      excerpts !== null && typeof excerpts === "object"
        ? (excerpts as AnswerCitations["excerpts"])
        : {},
    shown: Array.isArray(payload.shown) ? (payload.shown as AnswerCitations["shown"]) : [],
  };
}

function MessageBlock({ message, streaming }: { message: ChatMessage; streaming: boolean }) {
  const isUser = message.role === "user";
  const openFile = useUiStore((state) => state.openFile);
  const { citations, rootDirectory } = message;

  // Always the project the answer was asked in, not the one that is active now.
  function openRange(path: string, start: number, end: number) {
    if (rootDirectory) {
      openFile({ rootDirectory, path, line: start, endLine: end > start ? end : null });
    }
  }

  const openExcerpt = rootDirectory
    ? (excerpt: CitedExcerpt) => {
        if (excerpt.path != null && excerpt.start_line != null && excerpt.end_line != null) {
          openRange(excerpt.path, excerpt.start_line, excerpt.end_line);
        }
      }
    : undefined;
  const claimCount = citations?.claims.length ?? 0;
  const cited = citations?.claims.filter((claim) => claim.status === "cited").length ?? 0;
  // Fewer than half cited: say what the model was given, so the reader can look there.
  const showShown =
    citations !== undefined &&
    rootDirectory != null &&
    claimCount > 0 &&
    cited * 2 < claimCount &&
    citations.shown.length > 0;

  return (
    <article
      data-message-role={isUser ? "question" : "answer"}
      className={cn("group", isUser ? "font-sans" : "font-prose")}
    >
      <div className="mb-1 flex items-center gap-2">
        <span className="font-sans text-xs text-muted-foreground">
          {isUser ? "You" : "RIP"}
        </span>
        <Button
          variant="ghost"
          size="icon"
          aria-label="Copy message"
          onClick={() => {
            void navigator.clipboard.writeText(
              citations ? withPaths(message.content, citations) : message.content,
            );
            toast.success("Message copied");
          }}
          className="h-6 w-6 opacity-0 transition-opacity focus-visible:opacity-100 group-hover:opacity-100"
        >
          <Copy className="h-3 w-3" />
        </Button>
      </div>
      {message.note ? (
        <p className="mb-2 font-sans text-xs text-warning">{message.note}</p>
      ) : null}
      <div
        className={cn(
          "break-anywhere leading-relaxed text-foreground",
          isUser ? "text-sm" : "text-base",
        )}
      >
        {isUser ? (
          <p className="whitespace-pre-wrap">{message.content}</p>
        ) : message.content ? (
          <MarkdownMessage
            content={message.content}
            citations={citations}
            onOpenExcerpt={openExcerpt}
          />
        ) : (
          <p className="text-muted-foreground">Waiting for response...</p>
        )}
      </div>
      {!isUser && citations && claimCount > 0 ? (
        <p className="mt-2 font-sans text-xs text-muted-foreground">
          {`${cited} of ${claimCount} claims cite code`}
        </p>
      ) : null}
      {!isUser && message.content && !citations && !streaming ? (
        <p className="mt-2 font-sans text-xs text-muted-foreground">
          {message.completed
            ? "The citations of this answer could not be checked."
            : "This answer did not finish, so its citations were not checked."}
        </p>
      ) : null}
      {showShown && citations ? (
        <div className="mt-2 font-sans text-xs text-muted-foreground">
          <p>Code the model was shown</p>
          <ul className="mt-1 flex flex-wrap gap-1">
            {citations.shown.map((range) => {
              const lines = `${range.path}:${range.start_line}-${range.end_line}`;

              return (
                <li key={lines}>
                  <RangeButton
                    range={{ path: range.path, start: range.start_line, end: range.end_line }}
                    label={lines}
                    onOpen={() => openRange(range.path, range.start_line, range.end_line)}
                  />
                </li>
              );
            })}
          </ul>
        </div>
      ) : null}
    </article>
  );
}
