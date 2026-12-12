// Fails the Cloudflare Pages build if apps/web/dist is unsafe or too large to publish.
import { readdir, readFile, stat } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { loadEnv } from 'vite';

const web = fileURLToPath(new URL('../apps/web', import.meta.url));
const dist = path.join(web, 'dist');
const MAX_FILES = 2_000;
const MAX_BYTES = 5 * 1024 * 1024;
const PUBLIC_VARIABLES = ['VITE_APP_TITLE', 'VITE_SNAPSHOT_BASE_URL'];
const PRIVATE_MARKERS = ['127.0.0.1:8000', '/api/v1/', 'X-CSRF-Token'];
const problems = [];

// Names only: a value printed here would end up in the build log.
const env = loadEnv('pages', web, 'VITE_');
for (const name of Object.keys(env)) {
  if (!PUBLIC_VARIABLES.includes(name)) {
    problems.push(`${name} is not allowed: VITE_ values are public. Remove it.`);
  }
}

const headers = await readFile(path.join(dist, '_headers'), 'utf8').catch(() => '');
if (!headers.includes('Content-Security-Policy')) problems.push('_headers is missing.');
const base = env.VITE_SNAPSHOT_BASE_URL;
if (base) {
  const url = URL.canParse(base) ? new URL(base) : null;
  if (url?.protocol !== 'https:' || url.origin !== base) {
    problems.push('VITE_SNAPSHOT_BASE_URL must be a bare HTTPS origin such as https://host.');
  } else if (!headers.includes(`connect-src 'self' ${base};`)) {
    problems.push('Add the VITE_SNAPSHOT_BASE_URL origin to connect-src in public/_headers.');
  }
}

const entries = await readdir(dist, { recursive: true, withFileTypes: true });
const files = entries.filter((entry) => entry.isFile());
const names = files.map((file) =>
  path.relative(dist, path.join(file.parentPath, file.name)).replaceAll('\\', '/'),
);
if (files.length > MAX_FILES) problems.push(`${files.length} files exceeds ${MAX_FILES}.`);
for (const required of ['index.html', 'data/404.html', 'assets/404.html']) {
  if (!names.includes(required)) problems.push(`${required} is missing.`);
}
// A root 404.html turns off the single-page fallback; a catch-all redirect hides assets.
for (const forbidden of ['404.html', '_redirects', '_worker.js']) {
  if (names.includes(forbidden)) problems.push(`${forbidden} must not be published.`);
}
for (const name of names) {
  const file = path.join(dist, name);
  if ((await stat(file)).size > MAX_BYTES) problems.push(`${name} exceeds 5 MiB.`);
  if (name.endsWith('.map')) problems.push(`${name} is a source map.`);
  if (!/\.(js|html|css)$/.test(name)) continue;
  const text = await readFile(file, 'utf8');
  for (const marker of PRIVATE_MARKERS) {
    if (text.includes(marker)) problems.push(`${name} contains private console code: ${marker}`);
  }
}

if (problems.length > 0) {
  console.error(`Public build rejected:\n- ${problems.join('\n- ')}`);
  process.exit(1);
}
console.log(`Public build accepted: ${files.length} files, no private console code.`);
