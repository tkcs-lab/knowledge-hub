// Writes licenses.txt (name, version, licence and licence text of every
// production dependency) into dist/reader/assets and dist/admin/assets.
// Run after the builds: `node scripts/licenses.mjs` from web/.
import { existsSync, mkdirSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const lock = JSON.parse(readFileSync(join(root, "package-lock.json"), "utf8"));

function licenseName(pkg) {
  const l = pkg.license ?? pkg.licenses;
  if (typeof l === "string") return l;
  if (l && typeof l === "object" && !Array.isArray(l)) return l.type ?? "UNKNOWN";
  if (Array.isArray(l)) return l.map((x) => x.type ?? x).join(" OR ");
  return "UNKNOWN";
}

const entries = [];
for (const [path, meta] of Object.entries(lock.packages ?? {})) {
  if (!path.startsWith("node_modules/") || meta.dev) continue;
  const dir = join(root, path);
  const manifest = join(dir, "package.json");
  if (!existsSync(manifest)) continue; // optional platform package not installed
  const pkg = JSON.parse(readFileSync(manifest, "utf8"));
  const file = readdirSync(dir).find((f) => /^(licen[cs]e|copying)(\..*)?$/i.test(f));
  const text = file ? readFileSync(join(dir, file), "utf8").trim() : "(no licence file shipped; see the package's repository)";
  entries.push({ name: pkg.name ?? path.replace(/^.*node_modules\//, ""), version: pkg.version ?? meta.version, license: licenseName(pkg), text });
}
entries.sort((a, b) => a.name.localeCompare(b.name) || a.version.localeCompare(b.version));

const out =
  "Open-source licences of the production dependencies of the Knowledge Hub web application\n\n" +
  entries.map((e) => `${"=".repeat(72)}\n${e.name} ${e.version}\nLicence: ${e.license}\n\n${e.text}\n`).join("\n");

let written = 0;
for (const dist of ["reader", "admin"]) {
  const dir = join(root, "dist", dist, "assets");
  if (!existsSync(join(root, "dist", dist))) continue;
  mkdirSync(dir, { recursive: true });
  writeFileSync(join(dir, "licenses.txt"), out);
  written += 1;
}
if (written === 0) {
  console.error("licenses: no dist/reader or dist/admin directory; build first");
  process.exit(1);
}
console.log(`licenses: ${entries.length} packages written to ${written} build(s)`);
