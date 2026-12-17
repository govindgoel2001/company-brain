// Dated headings belong to the log even if they use the same heading level as a section.
export const ENTRY = /^(?:#{2,4} |[-*] )(?:\*\*)?\[?(\d{4}-\d{2}-\d{2})/;
export const isSection = (line) => /^## /.test(line) && !ENTRY.test(line);

const reEsc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** [start, end) character offsets of "## <heading>" up to the next real section. */
export function sectionSpan(text, heading) {
  const m = new RegExp(`^## ${reEsc(heading)}[ \\t]*\\r?$`, "m").exec(text);
  if (!m) return null;
  const next = /^## .*$/gm;
  next.lastIndex = m.index + m[0].length;
  for (let h; (h = next.exec(text)); ) if (isSection(h[0])) return [m.index, h.index];
  return [m.index, text.length];
}

/**
 * Split a ledger into what precedes its Log entries, the entries, and what
 * follows the Log. Each entry keeps its own lines verbatim, trailing blank lines
 * included, so head + pre + entries + tail joined by "\n" is the original text.
 */
export function splitLog(text) {
  const lines = text.split("\n");
  const at = lines.findIndex((l) => /^## Log[ \t]*\r?$/.test(l));
  if (at < 0) return null;
  let end = lines.length;
  for (let i = at + 1; i < lines.length; i++) if (isSection(lines[i])) { end = i; break; }
  const pre = [], entries = [];
  for (let i = at + 1; i < end; i++) {
    const m = lines[i].match(ENTRY);
    if (m) entries.push({ date: m[1], lines: [lines[i]] });
    else if (entries.length) entries[entries.length - 1].lines.push(lines[i]);
    else pre.push(lines[i]);
  }
  return { head: lines.slice(0, at + 1), pre, entries, tail: lines.slice(end) };
}

export const joinLog = ({ head, pre, entries, tail }) =>
  [...head, ...pre, ...entries.flatMap((e) => e.lines), ...tail].join("\n");
