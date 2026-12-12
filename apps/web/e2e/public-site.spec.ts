// Runs only with PUBLIC_SITE_URL, against a Pages deployment or `wrangler pages dev`.
import { expect, test } from '@playwright/test';

test('HTML is secure, revalidated and served for client-side routes', async ({ request }) => {
  for (const path of ['/', '/compare/report', '/admin/login']) {
    const response = await request.get(path);
    expect(response.status(), path).toBe(200);
    expect(await response.text(), path).toContain('id="root"');
    const headers = response.headers();
    expect(headers['content-security-policy']).toContain("connect-src 'self'");
    expect(headers['x-content-type-options']).toBe('nosniff');
    expect(headers['cache-control']).not.toContain('immutable');
  }
});

test('plain HTTP redirects to HTTPS', async ({ request, baseURL }) => {
  test.skip(!baseURL?.startsWith('https://'), 'Local preview has no HTTPS.');
  const response = await request.get(baseURL!.replace('https://', 'http://'), { maxRedirects: 0 });
  expect([301, 308]).toContain(response.status());
  expect(response.headers()['location']).toMatch(/^https:\/\//);
});

test('hashed assets are immutable and missing files are real 404s', async ({ request }) => {
  const html = await (await request.get('/')).text();
  const script = /src="(\/assets\/[^"]+\.js)"/.exec(html)?.[1];
  expect(script).toBeTruthy();
  const asset = await request.get(script!);
  expect(asset.headers()['cache-control']).toBe('public, max-age=31536000, immutable');
  for (const path of ['/assets/missing.js', '/data/v1/missing.json', '/data/v1/reports/x.json']) {
    expect((await request.get(path)).status(), path).toBe(404);
  }
});

test('the snapshot manifest is revalidated JSON or a 404', async ({ request }) => {
  const response = await request.get('/data/v1/manifest.json');
  if (response.status() === 404) return; // No reviewed release yet: the site shows DEMO DATA.
  expect(response.status()).toBe(200);
  expect(response.headers()['content-type']).toContain('application/json');
  expect(response.headers()['cache-control']).not.toContain('immutable');
  const manifest = (await response.json()) as { reports: Array<{ path: string }> };
  for (const report of manifest.reports) {
    const asset = await request.get(report.path);
    expect(asset.status()).toBe(200);
    expect(asset.headers()['cache-control']).toContain('immutable');
  }
});

test('pages stay on this origin, satisfy the CSP and expose no admin console', async ({
  page,
  baseURL,
}) => {
  const origin = new URL(baseURL!).origin;
  const foreign: string[] = [];
  const violations: string[] = [];
  page.on('request', (request) => {
    const url = new URL(request.url());
    if (url.protocol.startsWith('http') && url.origin !== origin) foreign.push(request.url());
  });
  page.on('console', (message) => {
    if (message.text().includes('Content Security Policy')) violations.push(message.text());
  });
  page.on('pageerror', (error) => violations.push(error.message));

  for (const path of ['/experiments', '/models', '/reports', '/methodology']) {
    await page.goto(path);
    await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  }
  await page.goto('/compare');
  await expect(page.locator('.plotly-chart .plot-container').first()).toBeVisible();
  await page.goto('/admin/login');
  await expect(page.getByRole('heading', { name: 'Administration is local' })).toBeVisible();
  await expect(page.locator('input[type="password"]')).toHaveCount(0);

  expect(foreign).toEqual([]);
  expect(violations).toEqual([]);
});
