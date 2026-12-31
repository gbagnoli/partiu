import { expect, test } from '@playwright/test';
import { BROWSER_STATE, requireSeededTrip } from './support/seed';

test.use({ storageState: BROWSER_STATE, serviceWorkers: 'block' });

test('trip cover picker searches Commons and changes the cover', async ({ page }) => {
  const tripId = requireSeededTrip();
  await page.route(`**/api/trips/${tripId}/image/search?**`, async (route) => route.fulfill({ json: [
    { page_id: 321, title: 'Lisbon waterfront', thumbnail_url: '/mock/commons.jpg', source_url: 'https://commons.wikimedia.org/wiki/File:Lisbon.jpg', license: 'CC0' },
  ] }));
  await page.route(`**/api/trips/${tripId}/image/select`, async (route) => route.fulfill({ status: 204 }));
  await page.route(`**/api/trips/${tripId}/image`, async (route) => route.fulfill({ status: 200, contentType: 'image/jpeg', body: 'mock' }));
  await page.goto(`/#/trips/${tripId}`);
  const trigger = page.getByRole('button', { name: /choose cover photo/i });
  await expect(trigger).toBeVisible();
  await trigger.click();
  await page.getByLabel(/search by keyword/i).fill('Lisbon');
  await page.getByRole('button', { name: /^search$/i }).click();
  await expect(page.getByText('Lisbon waterfront')).toBeVisible();
  await page.getByRole('button', { name: /use this photo/i }).click();
  await expect(trigger).toHaveAttribute('aria-expanded', 'false');
});

test('an image load failure never triggers automatic random replacement', async ({ page }) => {
  const tripId = requireSeededTrip();
  let refreshRequests = 0;
  await page.route(`**/api/trips/${tripId}/image/refresh`, (route) => { refreshRequests++; return route.fulfill({ json: { ok: true } }); });
  await page.route(`**/api/trips/${tripId}/image`, (route) => route.fulfill({ status: 404 }));
  await page.goto(`/#/trips/${tripId}`);
  await expect(page.getByRole('button', { name: /choose cover photo/i })).toBeVisible();
  await expect.poll(() => refreshRequests).toBe(0);
});

test('uploads a cover through the backend and keeps it after reload', async ({ page }) => {
  const created = await page.request.post('/api/trips', { data: { name: 'E2E cover upload', start_date: '2027-06-01', end_date: '2027-06-02' } });
  expect(created.ok(), await created.text()).toBeTruthy();
  const { id } = await created.json() as { id: string };
  try {
    await page.goto(`/#/trips/${id}`);
    await page.getByRole('button', { name: /choose cover photo/i }).click();
    // A valid 1x1 PNG; the upload goes to the real backend endpoint.
    const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/l1sAAAAASUVORK5CYII=', 'base64');
    await page.getByLabel(/upload a photo/i).setInputFiles({ name: 'cover.png', mimeType: 'image/png', buffer: png });
    await expect.poll(async () => (await page.request.get(`/api/trips/${id}/image`)).status()).toBe(200);
    await expect(page.getByRole('button', { name: /choose cover photo/i })).toHaveAttribute('aria-expanded', 'false');
    await expect(page.locator('.trip-detail-cover-img')).toHaveAttribute('src', new RegExp(`/api/trips/${id}/image\\?t=`));
    await page.reload();
    await expect(page.locator('.trip-detail-cover-img')).toBeVisible();
    await expect.poll(() => page.locator('.trip-detail-cover-img').evaluate((img: HTMLImageElement) => img.naturalWidth)).toBeGreaterThan(0);
  } finally {
    await page.request.delete(`/api/trips/${id}`);
  }
});
