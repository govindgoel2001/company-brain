#!/usr/bin/env node
/*
 * ledger-archive: keep each ledger short enough to read at the start of a session.
 *
 *   node bin/ledger-archive.mjs              dry run: what would move, per ledger
 *   node bin/ledger-archive.mjs --apply      move it
 *   node bin/ledger-archive.mjs --days 21    a different age (default 14)
 *
 * Moves Log entries older than the cutoff from state/<dept>.md to the end of
 * state/archive/<dept>.md, verbatim and in their original order. Everything
 * above the Log (scoreboard, in flight, friction, cross-references) stays put.
 * The indexer walks state/ recursively and files anything under it as a ledger,
 * so archived entries are still found by search.
 *
 * Writes nothing unless every line of the ledger and its archive before the
 * move is present exactly as often across both files after it, and every entry
 * is in exactly one of them. Both files are read back from disk and checked
 * again after writing.
 */
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { splitLog, joinLog } from "./lib/ledger.mjs";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

export const cutoffFor = (days, now = new Date()) =>
  new Date(now.getTime() - days * 864e5).toLocaleDateString("en-CA");

function archiveHeader(id) {
  const name = id[0].toUpperCase() + id.slice(1);
  return [
    "---", `department: ${id}`, `archive_of: state/${id}.md`, "---", "",
    `# ${name} ledger archive`, "",
    `Older log entries from \`state/${id}.md\`. Search includes this archive.`, "",
    "## Log", "",
  ].join("\n");
}

/** What a move would produce: the new ledger text, the new archive text, and what moved. */
export function plan(ledgerText, archiveText, id, cutoff) {
  const led = splitLog(ledgerText);
  if (!led) return null;
  const moving = led.entries.filter((e) => e.date < cutoff);
  const keeping = led.entries.filter((e) => e.date >= cutoff);
  let ledger = joinLog({ ...led, entries: keeping });
  if (!ledger.endsWith("\n")) ledger += "\n";
  let archive = archiveText ?? archiveHeader(id);
  if (moving.length) {
    archive = archive.replace(/\s*$/, "\n\n") + moving.map((e) => e.lines.join("\n").replace(/\s*$/, "")).join("\n\n") + "\n";
  }
  return { ledger, archive, moved: moving, kept: keeping.length };
}

const count = (arr) => arr.reduce((m, x) => m.set(x, (m.get(x) || 0) + 1), new Map());
const nonBlank = (t) => t.split("\n").map((l) => l.replace(/\s+$/, "")).filter(Boolean);
const entryKeys = (t) => (splitLog(t)?.entries ?? []).map((e) => e.lines.join("\n").replace(/\s*$/, ""));

/** Throws unless before and after hold the same lines and the same entries, each exactly as often. */
export function verify(before, after) {
  const problems = [];
  for (const [what, f] of [["line", nonBlank], ["entry", entryKeys]]) {
    const a = count([...f(before.ledger), ...(before.archive ? f(before.archive) : [])]);
    const b = count([...f(after.ledger), ...f(after.archive)]);
    // The archive header is new on the first move; it is the only thing allowed to appear.
    if (!before.archive && what === "line") for (const l of nonBlank(archiveHeader(after.id))) b.set(l, (b.get(l) || 0) - 1);
    for (const k of new Set([...a.keys(), ...b.keys()])) {
      const x = a.get(k) || 0, y = b.get(k) || 0;
      if (x !== y) problems.push(`${what} present ${x} time(s) before, ${y} after: ${k.slice(0, 80)}`);
    }
  }
  const archived = entryKeys(after.archive), kept = new Set(entryKeys(after.ledger));
  for (const k of archived) if (kept.has(k)) problems.push(`entry in both ledger and archive: ${k.slice(0, 80)}`);
  if (problems.length) throw new Error(`${after.id}: ${problems.length} problem(s)\n  ${problems.slice(0, 10).join("\n  ")}`);
}

// The session recorder appends to a ledger under "<ledger>.lock" (see withLock in
// bin/hooks/stop-log-session.mjs). Taking the same lock here means a line it
// appends cannot land between this read and this write and be lost.
const LOCK_STALE_MS = 60_000;
function withLockSync(file, fn) {
  const lock = file + ".lock", deadline = Date.now() + 30_000;
  for (;;) {
    try { fs.writeFileSync(lock, String(process.pid), { flag: "wx" }); break; }
    catch (e) {
      if (e.code !== "EEXIST") throw e;
      let age = Infinity; try { age = Date.now() - fs.statSync(lock).mtimeMs; } catch {}
      if (age > LOCK_STALE_MS) { try { fs.unlinkSync(lock); } catch {} continue; }
      if (Date.now() > deadline) throw new Error(`could not lock ${file} after 30s`);
      Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 250);
    }
  }
  try { return fn(); } finally { try { fs.unlinkSync(lock); } catch {} }
}

function main() {
  const argv = process.argv.slice(2);
  const APPLY = argv.includes("--apply");
  const days = argv.includes("--days") ? Number(argv[argv.indexOf("--days") + 1]) : 14;
  if (!Number.isInteger(days) || days < 1 || days > 36500) {
    console.error("--days must be an integer from 1 to 36500"); process.exit(2);
  }
  const cutoff = cutoffFor(days);
  const state = path.join(ROOT, "state"), arch = path.join(state, "archive");
  if (!fs.existsSync(state)) {
    console.log("No ledgers yet. Run npm run init to create them."); return;
  }
  if (fs.lstatSync(state).isSymbolicLink() || fs.lstatSync(arch, { throwIfNoEntry: false })?.isSymbolicLink()) {
    throw new Error("Expected regular state and archive directories.");
  }
  console.log(`${APPLY ? "Moving" : "Would move"} Log entries dated before ${cutoff} (${days} days).`);
  let total = 0;
  const one = (f, ledgerPath, archivePath) => {
    const id = f.slice(0, -3);
    const before = { id, ledger: fs.readFileSync(ledgerPath, "utf8"),
      archive: fs.existsSync(archivePath) ? fs.readFileSync(archivePath, "utf8") : null };
    const p = plan(before.ledger, before.archive, id, cutoff);
    if (!p) { console.log(`  ${f}: no "## Log", skipped`); return 0; }
    if (!p.moved.length) { console.log(`  ${f}: nothing older than ${cutoff} (${p.kept} entries)`); return 0; }
    verify(before, { id, ledger: p.ledger, archive: p.archive });
    const kb = (s) => (Buffer.byteLength(s) / 1024).toFixed(0);
    console.log(`  ${f}: ${p.moved.length} of ${p.moved.length + p.kept} entries, ${kb(before.ledger)} KB -> ${kb(p.ledger)} KB`);
    if (!APPLY) return p.moved.length;
    fs.mkdirSync(arch, { recursive: true });
    fs.writeFileSync(archivePath, p.archive);   // archive first: a crash between the two duplicates, never loses
    fs.writeFileSync(ledgerPath, p.ledger);
    verify(before, { id, ledger: fs.readFileSync(ledgerPath, "utf8"), archive: fs.readFileSync(archivePath, "utf8") });
    return p.moved.length;
  };
  for (const f of fs.readdirSync(state).filter((f) => f.endsWith(".md")).sort()) {
    const ledgerPath = path.join(state, f), archivePath = path.join(arch, f);
    if (!fs.lstatSync(ledgerPath).isFile() || fs.lstatSync(archivePath, { throwIfNoEntry: false })?.isSymbolicLink()) {
      throw new Error("Expected regular ledger and archive files.");
    }
    total += APPLY ? withLockSync(ledgerPath, () => one(f, ledgerPath, archivePath)) : one(f, ledgerPath, archivePath);
  }
  console.log(`${total} entr${total === 1 ? "y" : "ies"} ${APPLY ? "moved, checked on disk" : "would move; run with --apply"}.`);
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) main();
