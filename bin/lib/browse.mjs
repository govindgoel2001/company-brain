/**
 * Walking the disk from the dashboard, and handing a file to Windows.
 *
 * The sidebar in the Agents panel is a file tree, so it needs to list a folder,
 * read a small text file, and get out of the way when he wants the real thing:
 * open it in whatever program owns it, or show it sitting in Explorer.
 *
 * Opening a file reveals it in Explorer. The dashboard never launches the
 * selected file or gives the browser permission to change it.
 */

import { readdir, stat, readFile } from "node:fs/promises";
import { spawn } from "node:child_process";
import { realpathSync, statSync } from "node:fs";
import { join, dirname, resolve, extname, basename, sep } from "node:path";

const HOME = process.env.USERPROFILE || process.env.HOME || "";
const WIN = process.platform === "win32";

/*
 * A path is browsable if it sits under his home folder.
 *
 * That is wide on purpose: the repo, the vaults, the desktop and every cloned
 * project are all under it, and a narrower rule would keep the sidebar from
 * opening the folder the agent just named. It is still a boundary, and it
 * still stops a crafted path from walking into Windows itself.
 */
function within(root, p) {
  const a = resolve(root) + sep;
  const b = resolve(p);
  return b === resolve(root) || b.startsWith(a);
}

export function allowed(p) {
  if (!HOME || !p) return false;
  try {
    const real = realpathSync(p);
    return within(HOME, p) && within(realpathSync(HOME), real) &&
      !real.split(sep).some(part => /^(?:\.env(?:\..*)?|\.ssh|\.gnupg|\.aws|\.azure|\.kube|\.git|\.npmrc|credentials(?:\.json)?|auth\.json|\.mcp\.json)$/i.test(part));
  } catch {
    return false;
  }
}

/* Skip generated output and hidden credentials in the tree. */
const SKIP = new Set(["node_modules", ".git", "__pycache__", ".venv", "dist", ".next"]);

const TEXT = new Set([
  ".md", ".txt", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".json", ".yml", ".yaml",
  ".css", ".html", ".py", ".sh", ".ps1", ".sql", ".toml", ".ini", ".env", ".csv", ".log",
]);
const IMAGE = new Set([".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"]);

export function kindOf(name, isDir) {
  if (isDir) return "dir";
  const ext = extname(name).toLowerCase();
  if (IMAGE.has(ext)) return "image";
  if (TEXT.has(ext)) return "text";
  return "file";
}

/**
 * One folder, folders first then files, both alphabetical.
 *
 * Not recursive. The sidebar expands one level at a time, which keeps a click
 * on a folder with forty thousand descendants from being a mistake you cannot
 * take back.
 */
export async function listDir(path) {
  if (!allowed(path)) throw new Error("that path is outside your home folder");
  const names = await readdir(path, { withFileTypes: true });
  const out = [];
  for (const d of names) {
    if (SKIP.has(d.name)) continue;
    const full = join(path, d.name);
    if (!allowed(full)) continue;
    let size = 0;
    let modified = null;
    try {
      const s = await stat(full);
      size = s.size;
      modified = s.mtime.toISOString();
    } catch {
      continue;   // a junction to somewhere that is gone, or a locked file
    }
    out.push({
      name: d.name,
      path: full,
      dir: d.isDirectory(),
      kind: kindOf(d.name, d.isDirectory()),
      size,
      modified,
    });
  }
  out.sort((a, b) => (a.dir === b.dir ? a.name.localeCompare(b.name) : a.dir ? -1 : 1));
  const parent = dirname(path);
  return {
    path,
    name: basename(path) || path,
    parent: parent !== path && allowed(parent) ? parent : null,
    entries: out,
  };
}

/** The first slice of a text file, for the preview pane. */
export async function peek(path, max = 80_000) {
  if (!allowed(path)) throw new Error("that path is outside your home folder");
  const s = await stat(path);
  if (s.isDirectory()) throw new Error("that is a folder");
  const kind = kindOf(path, false);
  if (kind !== "text") return { path, kind, size: s.size, text: null };
  const buf = await readFile(path);
  return {
    path,
    kind,
    size: s.size,
    truncated: buf.length > max,
    text: buf.subarray(0, max).toString("utf8"),
  };
}

/**
 * Hand it to Windows.
 *
 * Reveal selects the file. Open shows the containing folder.
 *
 * Explorer receives an argument array and can return a nonzero status on success.
 */
export function reveal(path, { select = true } = {}) {
  if (!allowed(path)) throw new Error("that path is outside your home folder");
  if (!WIN) throw new Error("this only knows how to do it on Windows");
  const file = realpathSync(path);
  const args = select ? [`/select,${file}`] : [statSync(file).isDirectory() ? file : dirname(file)];
  const p = spawn("explorer.exe", args, {
    windowsVerbatimArguments: false,
    windowsHide: false,
    detached: true,
    stdio: "ignore",
  });
  p.unref();
  return { path, folder: select ? dirname(path) : path };
}
