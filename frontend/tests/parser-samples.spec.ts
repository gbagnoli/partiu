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
    data: { eml: 'From: Sample Hotel <booking@hotel.example>\nSubject: Hotel booking confirmation\n\nHotel Example\nCheck-in: 2027-04-12\nCheck-out: 2027-04-15' },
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
    await panel.getByLabel('Expected results (JSON)').fill(JSON.stringify({
      schema_version: 1,
      reservations: [{ type: 'stay', name: 'Hotel Example', check_in: '2027-04-12', check_out: '2027-04-15' }],
    }, null, 2));
    const approval = page.waitForResponse((response) =>
      response.url().endsWith(`/api/parser-samples/${id}`)
      && response.request().method() === 'PUT'
      && response.status() === 200,
    );
    await panel.getByRole('button', { name: 'Approve and save' }).click();
    await approval;
    const approved = await page.request.get(`/api/parser-samples/${id}`);
    expect((await approved.json()).status).toBe('approved');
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
