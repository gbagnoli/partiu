import { test, expect } from '@playwright/test';
import { ACCOUNTS } from './support/accounts';
import { requireSeededServer } from './support/seed';
import { signInPage } from './support/session';

const USER = ACCOUNTS.parserSampleUser.username;
const PASS = ACCOUNTS.parserSampleUser.password;

test('opt-in samples can be reviewed, approved, exported and deleted', async ({ page }) => {
  requireSeededServer();
  await signInPage(page, USER, PASS);
  const preference = await page.request.put('/api/parser-samples/preference', { data: { enabled: true } });
  expect(preference.ok()).toBeTruthy();
  const submitted = await page.request.post('/api/parser-samples', {
    data: { eml: 'From: Sample Airline <booking@airline.example>\nSubject: Booking\n\nFlight details' },
  });
  expect(submitted.ok()).toBeTruthy();
  const { id } = await submitted.json();
  try {
    await page.goto('/#/settings');
    const panel = page.getByTestId('parser-samples');
    await expect(panel).toBeVisible();
    const sample = panel.getByRole('button', { name: /submitted/ });
    await expect(sample).toBeVisible();
    await sample.click();
    await panel.getByLabel('Expected results (JSON)').fill(JSON.stringify({ schema_version: 1, reservations: [] }, null, 2));
    await panel.getByRole('button', { name: 'Approve and save' }).click();
    const exported = await page.request.get(`/api/parser-samples/${id}/export`);
    expect(exported.ok()).toBeTruthy();
    expect(exported.headers()['cache-control']).toContain('no-store');
    expect(exported.headers()['content-type']).toContain('application/zip');
    const deleted = await page.request.delete(`/api/parser-samples/${id}`);
    expect(deleted.status()).toBe(204);
  } finally {
    await page.request.put('/api/parser-samples/preference', { data: { enabled: false } });
  }
});
