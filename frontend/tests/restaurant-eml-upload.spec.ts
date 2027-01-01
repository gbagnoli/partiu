import { test, expect } from '@playwright/test';
import { BROWSER_STATE } from './support/seed';

test.use({ storageState: BROWSER_STATE });
test.use({ serviceWorkers: 'block' });

test('reports restaurant planner bookings after uploading an email', async ({ page }) => {
  await page.route('**/api/sync/upload-eml', async (route) => {
    await route.fulfill({ json: {
      emails_processed: 1,
      flights_created: 0,
      flights_updated: 0,
      stays_created: 0,
      bookings_created: 1,
      flights_cancelled: 0,
    } });
  });

  await page.goto('/#/trips');
  const upload = page.locator('input[type="file"]');
  await expect(page.getByRole('button', { name: 'Upload .eml' })).toBeVisible();
  await upload.setInputFiles({
    name: 'restaurant-confirmation.eml',
    mimeType: 'message/rfc822',
    buffer: Buffer.from('Subject: Synthetic restaurant booking\n\nSynthetic confirmation'),
  });

  await expect(page.getByText('1 restaurant or event booking(s) added to planner')).toBeVisible();
  await expect(page.getByText('No flights or stays found in the uploaded file(s)')).toHaveCount(0);
});
