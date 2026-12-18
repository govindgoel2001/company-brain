#!/usr/bin/env node
/*
 * ledger-archive-test: does archiving move exactly the old Log entries, lose
 * nothing, and does the recorder append at the true end of a section?
 *
 *   node bin/ledger-archive-test.mjs
 *
 * Synthetic ledgers only; nothing under state/ is read or written.
 */
import { plan, verify } from "./ledger-archive.mjs";
import { sectionSpan, splitLog } from "./lib/ledger.mjs";

let pass = 0, fail = 0;
const ok = (cond, what) => { if (cond) pass++; else { fail++; console.log(`FAIL  ${what}`); } };
const throws = (fn) => { try { fn(); return false; } catch { return true; } };

const LEDGER = `---
department: labs
updated: 2026-09-28
---

# Labs ledger

## In flight

- something open

## Cross-references

- 2026-08-01 · an old cross-reference, which is not in the Log and stays

## Log

- 2026-08-14 · old bullet
  its continuation line

### 2026-09-28: a newer heading entry

Body of the newer entry.
- 2026-09-01 · a recorder line glued to that body, old, so it moves

## 2026-09-14 A dated entry written one level too high

Body of the misleveled entry.

## 2026-09-20 A newer misleveled entry

Its body.

- 2026-10-01 · the newest line
`;

// 1. The move itself.
const p = plan(LEDGER, null, "labs", "2026-09-17");
ok(p.moved.length === 3 && p.kept === 3, `3 moved and 3 kept, got ${p.moved.length} and ${p.kept}`);
for (const gone of ["old bullet", "its continuation line", "glued to that body", "Body of the misleveled entry"]) {
  ok(!p.ledger.includes(gone), `ledger no longer holds "${gone}"`);
  ok(p.archive.includes(gone), `archive holds "${gone}"`);
}
for (const kept of ["an old cross-reference", "Body of the newer entry.", "A newer misleveled entry", "the newest line", "## In flight"]) {
  ok(p.ledger.includes(kept), `ledger keeps "${kept}"`);
  ok(!p.archive.includes(kept), `archive does not take "${kept}"`);
}
const order = ["old bullet", "glued to that body", "Body of the misleveled entry"].map((s) => p.archive.indexOf(s));
ok(order.every((x, i) => i === 0 || x > order[i - 1]), "archive keeps the original order");
ok(p.ledger.endsWith("\n"), "ledger still ends with a newline");
const before = { id: "labs", ledger: LEDGER, archive: null };
ok(!throws(() => verify(before, { id: "labs", ledger: p.ledger, archive: p.archive })), "verify accepts the real move");

// 2. verify must catch damage: a lost line, an entry left in both files, an extra line.
ok(throws(() => verify(before, { id: "labs", ledger: p.ledger.replace("Its body.\n", ""), archive: p.archive })), "verify catches a lost line");
ok(throws(() => verify(before, { id: "labs", ledger: p.ledger + "\n- 2026-08-14 · old bullet\n  its continuation line\n", archive: p.archive })), "verify catches an entry in both files");
ok(throws(() => verify(before, { id: "labs", ledger: p.ledger, archive: p.archive + "\nsomething nobody wrote\n" })), "verify catches an invented line");

// 3. Running again moves nothing; a later cutoff appends to the existing archive.
const again = plan(p.ledger, p.archive, "labs", "2026-09-17");
ok(again.moved.length === 0 && again.archive === p.archive && again.ledger === p.ledger, "second run at the same cutoff changes nothing");
const later = plan(p.ledger, p.archive, "labs", "2026-09-25");
ok(later.moved.length === 1 && later.archive.startsWith(p.archive.trimEnd()), "later cutoff appends after what was already archived");
ok((later.archive.match(/^# Labs ledger archive$/gm) || []).length === 1, "the archive header is written once");
ok(!throws(() => verify({ id: "labs", ledger: p.ledger, archive: p.archive }, { id: "labs", ledger: later.ledger, archive: later.archive })), "verify accepts the second move");
ok(splitLog(later.archive).entries.length === 4, "the archive parses back into 4 entries");

// 4. Where the recorder appends. The old rule ended a section at any "## ", so
// "Log" ended at the misleveled entry and new lines landed mid-file.
const oldSpan = (s, h) => { const i = s.indexOf("## " + h); const n = [...s.matchAll(/^## /gm)].map((m) => m.index).find((x) => x > i); return [i, n ?? s.length]; };
const [, logEnd] = sectionSpan(LEDGER, "Log");
ok(logEnd === LEDGER.length, "Log runs to the end of the file, past the misleveled entries");
ok(oldSpan(LEDGER, "Log")[1] < LEDGER.length, "the old rule stops early on this ledger (the bug this guards)");
const [xs, xe] = sectionSpan(LEDGER, "Cross-references");
ok(LEDGER.slice(xe).startsWith("## Log"), "Cross-references ends where the Log starts");
ok(LEDGER.slice(xs, xe).includes("an old cross-reference"), "Cross-references holds its own entry");
ok(sectionSpan(LEDGER, "Logbook") === null && sectionSpan("## Logistics\n", "Log") === null, "a heading only matches whole");

console.log(`${pass} passed, ${fail} failed`);
process.exitCode = fail ? 1 : 0;
