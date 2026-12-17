#!/usr/bin/env node
// Use an existing Python installation. No package installation or network on launch.
import { existsSync } from 'node:fs';
import { spawnSync } from 'node:child_process';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const dir = fileURLToPath(new URL('../workspace/', import.meta.url));
const win = process.platform === 'win32';
const venv = join(dir, '.venv', win ? 'Scripts/python.exe' : 'bin/python');
const python = process.env.VESPER_PYTHON || (existsSync(venv) ? venv : win ? 'python' : 'python3');
const args = process.argv.slice(2);
if (args.some(arg => arg !== '--demo')) {
  console.error('Usage: npm run workspace [-- --demo]');
  process.exit(2);
}
const demo = args.includes('--demo');
const env = {...process.env};
if (demo) {
  // Keep the demo in its own browser origin, storage and data directory.
  Object.assign(env, {
    VESPER_MODE: 'local', VESPER_WORK_ROOT: join(dir, 'example'),
    VESPER_DATA_DIR: join(dir, 'runtime', 'demo'),
    VESPER_DISPLAY_NAME: 'Acme', VESPER_DEMO: '1',
  });
}
const port = demo ? 48763 : Number(env.VESPER_PORT || 48760);
if (!Number.isInteger(port) || port < 1024 || port > 65535) {
  console.error('VESPER_PORT must be an integer between 1024 and 65535.');
  process.exit(2);
}
const run = argv => spawnSync(python, argv, {cwd: dir, env, stdio: 'inherit'});
const check = run(['-c', 'import sys, starlette, uvicorn; assert sys.version_info >= (3,10)']);
if (check.status !== 0) {
  console.error('Use Python 3.10+ and install workspace/requirements.txt. See workspace/README.md.');
  process.exit(1);
}
console.log('Vesper' + (demo ? ' demo' : '') + ' at http://127.0.0.1:' + port);
const result = run(['-m', 'uvicorn', 'server:app', '--host', '127.0.0.1', '--port', String(port),
  '--no-proxy-headers', '--no-access-log']);
process.exitCode = result.status ?? 1;
