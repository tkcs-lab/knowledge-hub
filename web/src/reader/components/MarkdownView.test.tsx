import "../../shared/theme/jsdomPolyfills";
import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import MarkdownView from "./MarkdownView";

describe("MarkdownView", () => {
  it("drops script elements", () => {
    const { container } = render(<MarkdownView source={"hello\n\n<script>alert(1)</script>"} />);
    expect(container.querySelector("script")).toBeNull();
    expect(container.textContent).not.toContain("alert(1)");
  });

  it("drops javascript: links but keeps the text", () => {
    const { container } = render(<MarkdownView source="[click](javascript:alert(1))" />);
    const a = container.querySelector("a");
    expect(a?.getAttribute("href") ?? "").not.toContain("javascript");
    expect(container.textContent).toContain("click");
  });

  it("drops images and keeps the alt text", () => {
    const { container } = render(<MarkdownView source="![the chart](https://x.test/a.png)" />);
    expect(container.querySelector("img")).toBeNull();
    expect(container.textContent).toContain("the chart");
  });

  it("opens absolute links safely and leaves relative ones", () => {
    const { container } = render(
      <MarkdownView source="[a](https://example.com) [b](/doc/1) [c](mailto:x@example.com)" />,
    );
    const [a, b, c] = Array.from(container.querySelectorAll("a"));
    expect(a.getAttribute("target")).toBe("_blank");
    expect(a.getAttribute("rel")).toBe("noopener noreferrer");
    expect(b.getAttribute("target")).toBeNull();
    expect(b.getAttribute("rel")).toBe("noopener noreferrer");
    expect(c.getAttribute("href")).toBe("mailto:x@example.com");
  });

  it("gives headings ids h-<slug>", () => {
    const { container } = render(<MarkdownView source={"# Hello, World!\n\n## Second part"} />);
    expect(container.querySelector("h1")?.id).toBe("h-hello-world");
    expect(container.querySelector("h2")?.id).toBe("h-second-part");
  });
});
