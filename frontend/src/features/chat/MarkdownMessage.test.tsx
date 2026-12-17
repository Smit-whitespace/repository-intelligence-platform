import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { AnswerCitations, Claim } from "@/types/api";
import { MarkdownMessage } from "./MarkdownMessage";

describe("MarkdownMessage", () => {
  it("renders bold and italic instead of showing the asterisks", () => {
    const { container } = render(
      <MarkdownMessage content="The **subtotal** is *rounded* to the cent." />,
    );

    expect(screen.getByText("subtotal").tagName).toBe("STRONG");
    expect(screen.getByText("rounded").tagName).toBe("EM");
    expect(container.textContent).not.toContain("*");
  });

  it("renders numbered and bulleted lists with inline formatting", () => {
    const { container } = render(
      <MarkdownMessage
        content={"1. **Subtotal**: sum the lines.\n2. Apply `apply_discount`.\n* A bullet"}
      />,
    );

    expect(screen.getByText("Subtotal").tagName).toBe("STRONG");
    expect(screen.getByText("apply_discount").tagName).toBe("CODE");
    expect(screen.getByText("1.")).toBeInTheDocument();
    expect(screen.getByText("2.")).toBeInTheDocument();
    expect(container.textContent).not.toContain("**");
    expect(container.textContent).not.toMatch(/^\* /m);
  });

  it("renders headings as headings, not '#' text", () => {
    render(<MarkdownMessage content={"## How totals work\nText."} />);

    expect(screen.getByText("How totals work").closest("h4")).not.toBeNull();
    expect(screen.queryByText(/##/)).toBeNull();
  });

  it("does not treat a lone asterisk or code contents as formatting", () => {
    render(<MarkdownMessage content={"Use `a * b * c` and 2 * 3 = 6."} />);

    expect(screen.getByText("a * b * c").tagName).toBe("CODE");
    expect(screen.getByText(/2 \* 3 = 6/)).toBeInTheDocument();
  });

  it("highlights every keyword in a code block", () => {
    // The highlighter used a global regex with .test(), whose lastIndex
    // carried over between calls and skipped every other keyword.
    const { container } = render(
      <MarkdownMessage content={"```python\ndef a():\n    return 1\ndef b():\n    return 2\n```"} />,
    );

    const highlighted = [...container.querySelectorAll("pre span.text-accent")].map(
      (span) => span.textContent,
    );

    expect(highlighted).toEqual(["def", "return", "def", "return"]);
  });
});

describe("MarkdownMessage citations", () => {
  const SERVICE = "backend/app/chat/service.py";
  const excerpt = (path: string, start: number, end: number, status: "valid" | "stale" = "valid") => ({
    path,
    start_line: start,
    end_line: end,
    status,
  });
  const citations = (
    claims: Claim[],
    excerpts: AnswerCitations["excerpts"] = {},
  ): AnswerCitations => ({ claims, excerpts, shown: [] });
  const unverified = (text: string, reason: Claim["reason"]): Claim => ({
    text,
    status: "unverified",
    reason,
    labels: [],
  });

  it("shows [E7] as muted text, not a button, before the citations arrive", () => {
    render(<MarkdownMessage content="`run` starts it [E7]." />);

    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.getByText("[E7]")).toHaveClass("text-muted-foreground");
  });

  it("turns a label into a button with the exact name and tooltip", () => {
    const onOpen = vi.fn();
    const known = excerpt(SERVICE, 49, 60);

    render(
      <MarkdownMessage
        content="`run` starts it [E7]."
        citations={citations([], { E7: known })}
        onOpenExcerpt={onOpen}
      />,
    );

    const button = screen.getByRole("button", {
      name: "Open backend/app/chat/service.py, lines 49 to 60",
    });
    expect(button.textContent).toBe("service.py:49");
    expect(button).toHaveAttribute("title", "Open backend/app/chat/service.py, lines 49 to 60");
    fireEvent.click(button);
    expect(onOpen).toHaveBeenCalledWith(known);
  });

  it("makes no button of a label inside longer code", () => {
    render(
      <MarkdownMessage
        content="`service.py [E7]` runs the search and `rows[E7]` reads."
        citations={citations([], { E7: excerpt(SERVICE, 49, 60) })}
        onOpenExcerpt={vi.fn()}
      />,
    );

    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.getByText("service.py [E7]").tagName).toBe("CODE");
    expect(screen.getByText("rows[E7]").tagName).toBe("CODE");
  });

  it("gives a code span of several labels one button each", () => {
    render(
      <MarkdownMessage
        content="`run` starts it `[E7][E8]` and `[E7], [E8]`."
        citations={citations([], { E7: excerpt(SERVICE, 49, 60), E8: excerpt(SERVICE, 70, 75) })}
        onOpenExcerpt={vi.fn()}
      />,
    );

    expect(screen.getAllByRole("button")).toHaveLength(4);
  });

  it("says line, not lines, for one line, and marks a stale button as changed", () => {
    render(
      <MarkdownMessage
        content="See [E1] and [E2]."
        citations={citations([], {
          E1: excerpt(SERVICE, 49, 49),
          E2: excerpt(SERVICE, 5, 6, "stale"),
        })}
        onOpenExcerpt={vi.fn()}
      />,
    );

    const one = screen.getByRole("button", { name: "Open backend/app/chat/service.py, line 49" });
    expect(one.textContent).toBe("service.py:49");
    const stale = screen.getByRole("button", {
      name: "Open backend/app/chat/service.py, lines 5 to 6. These lines no longer match the file.",
    });
    expect(stale.textContent).toBe("service.py:5changed");
    expect(stale).toHaveAttribute(
      "title",
      "Open backend/app/chat/service.py, lines 5 to 6. These lines no longer match the file.",
    );
  });

  it("gives a range of labels one button each", () => {
    render(
      <MarkdownMessage
        content="Together [E3-E5]."
        citations={citations([], {
          E3: excerpt("a.py", 1, 1),
          E4: excerpt("b.py", 2, 2),
          E5: excerpt("c.py", 3, 3),
        })}
        onOpenExcerpt={vi.fn()}
      />,
    );

    expect(screen.getAllByRole("button")).toHaveLength(3);
  });

  it("renders a group of more than three labels as muted text", () => {
    render(
      <MarkdownMessage
        content="Everything [E1-E999]."
        citations={citations([], { E1: excerpt("a.py", 1, 1) })}
        onOpenExcerpt={vi.fn()}
      />,
    );

    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.getByText("[E1-E999]")).toHaveClass("text-muted-foreground");
  });

  it("does not make a button of an unknown label", () => {
    render(
      <MarkdownMessage
        content="Maybe [E9] and [E8]."
        citations={citations([], { E9: { path: null, start_line: null, end_line: null, status: "unknown" } })}
        onOpenExcerpt={vi.fn()}
      />,
    );

    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.getByText("[E9]")).toBeInTheDocument();
    expect(screen.getByText("[E8]")).toBeInTheDocument();
  });

  it("works inside bold text and inside backticks", () => {
    render(
      <MarkdownMessage
        content="**Starts it [E1]** and `[E2]`."
        citations={citations([], { E1: excerpt("a.py", 1, 1), E2: excerpt("b.py", 2, 2) })}
        onOpenExcerpt={vi.fn()}
      />,
    );

    expect(screen.getAllByRole("button")).toHaveLength(2);
    expect(screen.getByRole("button", { name: /Open a\.py/ }).closest("strong")).not.toBeNull();
    expect(document.querySelector("code")).toBeNull();
  });

  it("leaves a fenced label as written", () => {
    render(
      <MarkdownMessage
        content={"```python\nx = [E7]\n```"}
        citations={citations([], { E7: excerpt("a.py", 1, 1) })}
        onOpenExcerpt={vi.fn()}
      />,
    );

    expect(screen.queryByRole("button", { name: /Open/ })).toBeNull();
    expect(document.querySelector("pre")?.textContent).toContain("x = [E7]");
  });

  it.each([
    ["missing", "No citation for this sentence."],
    ["too_broad", "Cites too much code to check quickly."],
    ["stale", "The cited lines no longer match the file."],
    ["unknown", "Cites code the model was not shown."],
  ] as const)("explains a %s claim in the marker tooltip", (reason, tip) => {
    render(
      <MarkdownMessage
        content="`A` runs. `B` stops."
        citations={citations([unverified("`B` stops.", reason)])}
        onOpenExcerpt={vi.fn()}
      />,
    );

    const mark = screen.getByText("unverified");
    expect(mark).toHaveAttribute("title", tip);
    expect(mark.textContent).toBe("unverified");
  });

  it("puts the marker after the claim it belongs to", () => {
    const { container } = render(
      <MarkdownMessage
        content={"`A` runs.\r\n`B` stops."}
        citations={citations([unverified("`A` runs.", "missing")])}
      />,
    );

    const lines = container.querySelectorAll("p");
    expect(lines[0]).toHaveTextContent("unverified");
    expect(lines[1]).not.toHaveTextContent("unverified");
  });

  it("does not let the model fake a marker before the citations arrive", () => {
    render(<MarkdownMessage content={"Fake \uE0000\uE001 mark."} />);

    expect(screen.queryByText("unverified")).toBeNull();
  });

  it("does not let the model fake a marker", () => {
    render(
      <MarkdownMessage
        content={"Fake \uE0000\uE001 mark."}
        citations={citations([unverified("Nothing here.", "missing")])}
      />,
    );

    expect(screen.queryByText("unverified")).toBeNull();
  });
});
