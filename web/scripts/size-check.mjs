// Fails above 350 KiB: gzip size of the reader entry chunk and its static imports.
import { existsSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { gzipSync } from "node:zlib";

const LIMIT = 350 * 1024;
const dist = join(resolve(dirname(fileURLToPath(import.meta.url)), ".."), "dist", "reader");
const manifestPath = join(dist, ".vite", "manifest.json");
if (!existsSync(manifestPath)) {
  console.error(`size-check: ${manifestPath} is missing; run the reader build first`);
  process.exit(2);
}
const manifest = JSON.parse(readFileSync(manifestPath, "utf8"));
const entry = Object.keys(manifest).find((k) => manifest[k].isEntry);
if (!entry) {
  console.error("size-check: no entry chunk in the manifest");
  process.exit(2);
}

const seen = new Set();
const files = [];
(function walk(key) {
  if (seen.has(key)) return;
  seen.add(key);
  const chunk = manifest[key];
  files.push(chunk.file);
  for (const dep of chunk.imports ?? []) walk(dep); // static imports only, not dynamicImports
})(entry);

let total = 0;
for (const file of files) {
  const size = gzipSync(readFileSync(join(dist, file))).length;
  total += size;
  console.log(`${(size / 1024).toFixed(1).padStart(8)} KiB  ${file}`);
}
console.log(`${(total / 1024).toFixed(1).padStart(8)} KiB  total (limit ${LIMIT / 1024} KiB)`);
if (total > LIMIT) {
  console.error("size-check: initial JavaScript exceeds the limit");
  process.exit(1);
}
