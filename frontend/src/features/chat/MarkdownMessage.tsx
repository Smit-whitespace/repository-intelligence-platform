import { Copy } from "lucide-react";
import { Fragment, useMemo } from "react";
import { toast } from "sonner";
import type { AnswerCitations, CitedExcerpt } from "@/types/api";
import { LabelGroup, UnverifiedMark } from "./CitationMarks";
import { LABELS, MARK_CLOSE, MARK_OPEN, markUnverified, stripMarks } from "./citations";

type MarkdownMessageProps = {
  content: string;
  /** How the answer's claims were checked. Without it, labels stay muted text. */
  citations?: AnswerCitations;
  onOpenExcerpt?: (excerpt: CitedExcerpt) => void;
};

/** What the inline renderers need to turn labels and marks into elements. */
type Citing = Pick<MarkdownMessageProps, "citations" | "onOpenExcerpt">;

/** A label group, or a mark; one capture group, so split() keeps both. */
const LABEL_OR_MARK = new RegExp(`(${LABELS.source}|${MARK_OPEN}\\d+${MARK_CLOSE})`);
const MARK = new RegExp(`^${MARK_OPEN}(\\d+)${MARK_CLOSE}$`);
const LABEL_ONLY_CODE = new RegExp(`^\`${LABELS.source}\`$`);

type Segment =
  | {
      type: "code";
      language: string;
      content: string;
    }
  | {
      type: "text";
      content: string;
    };

export function MarkdownMessage({ content, citations, onOpenExcerpt }: MarkdownMessageProps) {
  // Marks go into the content as private-use characters; any the model wrote are
  // stripped first so it cannot fake one.
  const marked = useMemo(
    () => (citations ? markUnverified(content, citations) : stripMarks(content)),
    [content, citations],
  );
  const segments = parseMarkdown(marked);
  const citing = { citations, onOpenExcerpt };

  return (
    <div className="space-y-4">
      {segments.map((segment, index) =>
        segment.type === "code" ? (
          <CodeBlock
            key={`${segment.type}-${index}`}
            code={segment.content}
            language={segment.language}
          />
        ) : (
          <TextBlock key={`${segment.type}-${index}`} content={segment.content} citing={citing} />
        ),
      )}
    </div>
  );
}

function TextBlock({ content, citing }: { content: string; citing: Citing }) {
  const lines = content
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);

  if (!lines.length) {
    return null;
  }

  return <div className="space-y-2 leading-7">{lines.map((line, index) => renderLine(line, index, citing))}</div>;
}

/** One line of a text block: a heading, a list item or a paragraph. */
function renderLine(line: string, index: number, citing: Citing) {
  const key = `${line}-${index}`;

  const heading = /^#{1,6}\s+(.*)$/.exec(line);

  if (heading) {
    return (
      <h4 key={key} className="pt-1 font-semibold text-foreground">
        {renderInline(heading[1], citing)}
      </h4>
    );
  }

  const numbered = /^(\d+)[.)]\s+(.*)$/.exec(line);

  if (numbered) {
    return (
      <p key={key} className="flex gap-2 pl-1">
        <span className="shrink-0 text-muted-foreground">{numbered[1]}.</span>
        <span className="min-w-0">{renderInline(numbered[2], citing)}</span>
      </p>
    );
  }

  const bullet = /^[-*+]\s+(.*)$/.exec(line);

  if (bullet) {
    return (
      <p key={key} className="flex gap-2 pl-1">
        <span className="shrink-0 text-muted-foreground">•</span>
        <span className="min-w-0">{renderInline(bullet[1], citing)}</span>
      </p>
    );
  }

  return <p key={key}>{renderInline(line, citing)}</p>;
}

function CodeBlock({ code, language }: { code: string; language: string }) {
  return (
    <div className="overflow-hidden rounded-[var(--radius-sm)] border border-border bg-code-background">
      <div className="flex items-center justify-between border-b border-border bg-surface px-4 py-2">
        <span className="text-xs font-medium text-muted-foreground">
          {language || "code"}
        </span>
        <button
          type="button"
          onClick={() => {
            void navigator.clipboard.writeText(code);
            toast.success("Code copied");
          }}
          className="flex items-center gap-1.5 rounded-[4px] px-2 py-1 text-xs text-muted-foreground transition hover:bg-muted hover:text-foreground"
        >
          <Copy className="h-3 w-3" />
          Copy
        </button>
      </div>
      <pre className="overflow-x-auto p-4 font-mono text-xs leading-6 text-foreground">
        <code>{highlightCode(code)}</code>
      </pre>
    </div>
  );
}

function parseMarkdown(content: string): Segment[] {
  const segments: Segment[] = [];
  const fence = /```(\w+)?\n([\s\S]*?)```/g;
  let cursor = 0;
  let match: RegExpExecArray | null;

  while ((match = fence.exec(content))) {
    if (match.index > cursor) {
      segments.push({
        type: "text",
        content: content.slice(cursor, match.index),
      });
    }

    segments.push({
      type: "code",
      language: match[1] ?? "",
      content: match[2].trimEnd(),
    });
    cursor = match.index + match[0].length;
  }

  if (cursor < content.length) {
    segments.push({
      type: "text",
      content: content.slice(cursor),
    });
  }

  return segments.length
    ? segments
    : [
        {
          type: "text",
          content,
        },
      ];
}

/** Inline code first (its contents stay literal), then bold and italic. */
function renderInline(line: string, citing: Citing) {
  const parts = line.split(/(`[^`]+`)/g);

  return parts.map((part, index) =>
    LABEL_ONLY_CODE.test(part) ? (
      <span key={`${part}-${index}`}>{renderPlain(part.slice(1, -1), citing)}</span>
    ) : part.startsWith("`") && part.endsWith("`") && part.length > 1 ? (
      <code
        key={`${part}-${index}`}
        className="rounded bg-code-background px-1.5 py-0.5 font-mono text-[0.9em] text-foreground"
      >
        {part.slice(1, -1)}
      </code>
    ) : (
      <span key={`${part}-${index}`}>{renderEmphasis(part, citing)}</span>
    ),
  );
}

/**
 * `**bold**` and `*italic*` (or `__bold__` / `_italic_`). The marker must
 * hug the text, so arithmetic such as "2 * 3 = 6" stays as written.
 */
function renderEmphasis(text: string, citing: Citing) {
  const parts = text.split(/(\*\*[^*\s](?:[^*]*[^*\s])?\*\*|__[^_\s](?:[^_]*[^_\s])?__|\*[^*\s](?:[^*]*[^*\s])?\*|\b_[^_\s](?:[^_]*[^_\s])?_\b)/g);

  return parts.map((part, index) => {
    if (/^(\*\*|__).+\1$/.test(part)) {
      return (
        <strong key={index} className="font-semibold text-foreground">
          {renderPlain(part.slice(2, -2), citing)}
        </strong>
      );
    }

    if (/^([*_]).+\1$/.test(part) && part.length > 2) {
      return <em key={index}>{renderPlain(part.slice(1, -1), citing)}</em>;
    }

    return <Fragment key={index}>{renderPlain(part, citing)}</Fragment>;
  });
}

/** Plain text, with label groups as buttons and marks as the unverified marker. */
function renderPlain(text: string, { citations, onOpenExcerpt }: Citing) {
  if (!text) {
    return text;
  }

  return text.split(LABEL_OR_MARK).map((piece, index) => {
    // split() puts the captured label groups and marks at the odd positions.
    if (index % 2 === 0) {
      return piece;
    }

    const mark = MARK.exec(piece);

    return mark ? (
      <UnverifiedMark key={index} claim={citations?.claims[Number(mark[1])]} />
    ) : (
      <LabelGroup key={index} group={piece} citations={citations} onOpenExcerpt={onOpenExcerpt} />
    );
  });
}

function highlightCode(code: string) {
  const keywordPattern =
    /\b(const|let|var|function|return|if|else|for|while|class|def|import|from|type|interface|export|async|await|try|catch|except|true|false|null|None)\b/g;
  const tokens = code.split(keywordPattern);

  return tokens.map((token, index) =>
    keywordPattern.test(token) ? (
      <span key={`${token}-${index}`} className="text-accent">
        {token}
      </span>
    ) : (
      <span key={`${token}-${index}`}>{token}</span>
    ),
  );
}
