import type { Element, ElementContent, Root, RootContent } from "hast";
import type { ComponentProps } from "react";
import ReactMarkdown from "react-markdown";
import rehypeSanitize, { defaultSchema } from "rehype-sanitize";
import remarkGfm from "remark-gfm";

/** `h-<slug>`: lower case, every run of non-alphanumerics becomes one `-`. */
export function slug(text: string): string {
  return text
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, "-")
    .replace(/^-+|-+$/g, "");
}

function textOf(node: RootContent | Root): string {
  if (node.type === "text") return node.value;
  return "children" in node ? (node.children as RootContent[]).map(textOf).join("") : "";
}

// Images are never loaded: replace each by its alt text before the sanitizer runs.
function replaceImages(children: RootContent[]): RootContent[] {
  return children.map((child) => {
    if (child.type !== "element") return child;
    if (child.tagName === "img") {
      return { type: "text", value: String(child.properties?.alt ?? "") } as RootContent;
    }
    child.children = replaceImages(child.children) as ElementContent[];
    return child;
  });
}

function rehypeImagesToAlt() {
  return (tree: Root) => {
    tree.children = replaceImages(tree.children) as Root["children"];
  };
}

const HEADING = /^h[1-6]$/;
function addIds(node: Root | Element) {
  for (const child of node.children) {
    if (child.type !== "element") continue;
    if (HEADING.test(child.tagName)) child.properties = { ...child.properties, id: `h-${slug(textOf(child))}` };
    addIds(child);
  }
}

function rehypeHeadingIds() {
  return (tree: Root) => addIds(tree);
}

const schema = {
  ...defaultSchema,
  tagNames: (defaultSchema.tagNames ?? []).filter((t) => t !== "img"),
  protocols: { ...defaultSchema.protocols, href: ["http", "https", "mailto"] },
};

function isAbsolute(href: string): boolean {
  return /^[a-z][a-z0-9+.-]*:/i.test(href) || href.startsWith("//");
}

function Link(props: ComponentProps<"a"> & { node?: unknown }) {
  const { href, children } = props;
  const rest: Record<string, unknown> = { ...props };
  delete rest.node;
  const absolute = href !== undefined && isAbsolute(href);
  return (
    <a {...rest} href={href} rel="noopener noreferrer" target={absolute ? "_blank" : undefined}>
      {children}
    </a>
  );
}

interface Props {
  source: string;
}

export function MarkdownView({ source }: Props) {
  return (
    <ReactMarkdown
      remarkPlugins={[remarkGfm]}
      rehypePlugins={[rehypeImagesToAlt, [rehypeSanitize, schema], rehypeHeadingIds]}
      components={{ a: Link }}
    >
      {source}
    </ReactMarkdown>
  );
}

export default MarkdownView;
