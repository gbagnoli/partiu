import { expect, test } from '@playwright/test';
import { BROWSER_STATE, requireSeededTrip } from './support/seed';

test.use({ storageState: BROWSER_STATE, serviceWorkers: 'block' });

test('trip cover picker searches Unsplash, pages results, and changes the cover', async ({ page }) => {
  const tripId = requireSeededTrip();
  await page.route(`**/api/trips/${tripId}/image/search?**`, async (route) => {
    const url = new URL(route.request().url());
    const pageNum = Number(url.searchParams.get('page') ?? '1');
    return route.fulfill({ json: pageNum === 1 ? { provider: 'unsplash', next_page: 2, items: [
      { photo_id: 'photo-321', title: 'Lisbon waterfront', thumbnail_url: 'https://images.unsplash.com/mock1', source_url: 'https://unsplash.com/photos/photo-321', license: 'Unsplash', photographer: 'Ada Travel', photographer_url: 'https://unsplash.com/@ada' },
    ] } : { provider: 'unsplash', next_page: null, items: [
      { photo_id: 'photo-654', title: 'Lisbon at dusk', thumbnail_url: 'https://images.unsplash.com/mock2', source_url: 'https://unsplash.com/photos/photo-654', license: 'Unsplash', photographer: 'Bea Travel', photographer_url: 'https://unsplash.com/@bea' },
    ] } });
  });
  let selectedPhoto = '';
  await page.route(`**/api/trips/${tripId}/image/select`, async (route) => {
    selectedPhoto = (await route.request().postDataJSON() as { photo_id: string }).photo_id;
    return route.fulfill({ json: { photographer: 'Bea Travel', photographer_url: 'https://unsplash.com/@bea', source_url: 'https://unsplash.com/photos/photo-654' } });
  });
  await page.route('https://images.unsplash.com/**', (route) => route.fulfill({ status: 200, contentType: 'image/jpeg', body: 'mock' }));
  await page.route(`**/api/trips/${tripId}/image`, async (route) => route.fulfill({ status: 200, contentType: 'image/jpeg', body: 'mock' }));
  await page.goto(`/#/trips/${tripId}`);
  const trigger = page.getByRole('button', { name: /choose cover photo/i });
  await expect(trigger).toBeVisible();
  await trigger.click();
  await page.getByLabel(/search by keyword/i).fill('Lisbon');
  await page.getByRole('button', { name: /^search$/i }).click();
  await expect(page.getByText('Lisbon waterfront')).toBeVisible();
  await expect(page.getByRole('link', { name: 'Ada Travel' })).toHaveAttribute('href', 'https://unsplash.com/@ada');
  await page.getByRole('button', { name: /show more photos/i }).click();
  await expect(page.getByText('Lisbon at dusk')).toBeVisible();
  await page.getByRole('button', { name: /use this photo/i }).nth(1).click();
  await expect.poll(() => selectedPhoto).toBe('photo-654');
  await expect(page.getByRole('link', { name: 'Bea Travel' })).toHaveAttribute('href', 'https://unsplash.com/@bea');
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

test('shows Wikimedia Commons results when that provider is returned', async ({ page }) => {
  const tripId = requireSeededTrip();
  await page.route(`**/api/trips/${tripId}/image/search?**`, (route) => route.fulfill({ json: {
    provider: 'commons', next_page: null, items: [{ page_id: 321, title: 'Lisbon archive', thumbnail_url: '/mock/commons.jpg', source_url: 'https://commons.wikimedia.org/wiki/File:Lisbon.jpg', license: 'CC0' }],
  } }));
  await page.goto(`/#/trips/${tripId}`);
  await page.getByRole('button', { name: /choose cover photo/i }).click();
  await page.getByLabel(/search by keyword/i).fill('Lisbon');
  await page.getByRole('button', { name: /^search$/i }).click();
  await expect(page.getByText('Results from Wikimedia Commons')).toBeVisible();
  await expect(page.getByText('Lisbon archive')).toBeVisible();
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
