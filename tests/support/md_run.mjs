// Usage: node md_run.mjs <cases.json>. Prints one result per case: the parsed blocks and the parse time.
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const mdPath = resolve(here, "../../src/knowledge_hub/panel/static/md.js");
const source = readFileSync(mdPath, "utf8");
const md = await import("data:text/javascript;base64," + Buffer.from(source).toString("base64"));

const cases = JSON.parse(readFileSync(process.argv[2], "utf8"));
const results = cases.map((c) => {
  const input = c.repeat ? c.repeat[0].repeat(c.repeat[1]) : c.input;
  const started = performance.now();
  const blocks = md.parse(input);
  const ms = performance.now() - started;
  const summary = blocks.length === 1 && blocks[0].t === "raw" ? { t: "raw", length: blocks[0].text.length } : null;
  return { name: c.name, blocks: summary ? [summary] : blocks, ms };
});
process.stdout.write(JSON.stringify(results));
