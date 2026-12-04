import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Button } from "./Button";
import { CopyBlock } from "./CopyBlock";
import { KeyValueList } from "./KeyValueList";
import { PageHeader } from "./PageHeader";

afterEach(() => {
  vi.restoreAllMocks();
});

function mockClipboard(writeText: (value: string) => Promise<void>) {
  Object.defineProperty(navigator, "clipboard", {
    value: { writeText },
    configurable: true,
  });
}

describe("Button", () => {
  it("styles the danger variant with the danger token", () => {
    render(<Button variant="danger">Delete</Button>);
    expect(screen.getByRole("button", { name: "Delete" })).toHaveClass("bg-danger");
  });

  it("keeps an accessible name for an icon button without children", () => {
    render(<Button size="icon" aria-label="Close" />);
    expect(screen.getByRole("button", { name: "Close" })).toBeInTheDocument();
  });

  it("defaults to type button", () => {
    render(<Button>Go</Button>);
    expect(screen.getByRole("button", { name: "Go" })).toHaveAttribute("type", "button");
  });
});

describe("PageHeader", () => {
  it("renders the title as a level 1 heading", () => {
    render(<PageHeader title="Settings" description="Tune it" />);
    expect(screen.getByRole("heading", { level: 1, name: "Settings" })).toBeInTheDocument();
    expect(screen.getByText("Tune it")).toBeInTheDocument();
  });
});

describe("KeyValueList", () => {
  it("renders labels as dt and values as dd", () => {
    render(
      <KeyValueList
        items={[
          { label: "Model", value: "local" },
          { label: "Files", value: 12 },
        ]}
      />,
    );
    const terms = screen.getAllByRole("term");
    const defs = screen.getAllByRole("definition");
    expect(terms.map((term) => term.textContent)).toEqual(["Model", "Files"]);
    expect(defs.map((def) => def.textContent)).toEqual(["local", "12"]);
    expect(terms[0].tagName).toBe("DT");
    expect(defs[0].tagName).toBe("DD");
  });
});

describe("CopyBlock", () => {
  it("copies the value and reports Copied", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    mockClipboard(writeText);
    render(<CopyBlock label="Command" value="rip serve" />);

    fireEvent.click(screen.getByRole("button", { name: "Copy" }));

    expect(writeText).toHaveBeenCalledWith("rip serve");
    expect(await screen.findByRole("button", { name: "Copied" })).toBeInTheDocument();
  });

  it("reports Copy failed when the clipboard rejects", async () => {
    mockClipboard(vi.fn().mockRejectedValue(new Error("denied")));
    render(<CopyBlock label="Command" value="rip serve" />);

    fireEvent.click(screen.getByRole("button", { name: "Copy" }));

    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Copy failed" })).toBeInTheDocument(),
    );
  });
});
