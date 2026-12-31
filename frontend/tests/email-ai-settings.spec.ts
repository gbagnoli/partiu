import { test, expect } from '@playwright/test';
import { ACCOUNTS } from './support/accounts';
import { requireSeededServer } from './support/seed';
import { signInPage } from './support/session';

test.use({ serviceWorkers: 'block' });

test('email AI diagnostics show provider usage and test only after charge confirmation', async ({ page }) => {
  requireSeededServer();
  await signInPage(page, ACCOUNTS.emailAiSettingsUser.username, ACCOUNTS.emailAiSettingsUser.password);
  let testCalls = 0;
  await page.route('**/api/settings/email-ai**', async (route) => {
    const method = route.request().method();
    if (method === 'GET') {
      await route.fulfill({ json: {
        configured: true, available: true, consent: true, mode: 'manual', provider: 'openai-compatible', model: 'e2e-synthetic',
        daily_limit: 20, calls_today: 2, input_tokens: 31, output_tokens: 8, successes: 2, failures: 0,
      } });
    } else if (method === 'POST') {
      testCalls += 1;
      await route.fulfill({ json: { outcome: 'extracted', input_tokens: 4, output_tokens: 1, calls_today: 3, daily_limit: 20 } });
    } else {
      await route.fulfill({ json: { configured: true, available: true, consent: true, mode: 'manual', provider: 'openai-compatible', model: 'e2e-synthetic', daily_limit: 20, calls_today: 2, input_tokens: 31, output_tokens: 8, successes: 2, failures: 0 } });
    }
  });

  await page.goto('/#/settings');
  const panel = page.getByTestId('email-ai-settings');
  await expect(panel).toBeVisible();
  await expect(panel).toContainText('e2e-synthetic');
  await expect(panel).toContainText('2 / 20');
  const button = panel.getByRole('button', { name: /test provider/i });
  page.once('dialog', (dialog) => dialog.dismiss());
  await button.click();
  expect(testCalls).toBe(0);
  page.once('dialog', (dialog) => dialog.accept());
  await button.click();
  await expect(panel).toContainText(/Test outcome: extracted/);
  expect(testCalls).toBe(1);
});
