import { expect, test } from '@playwright/test';

test.use({ storageState: { cookies: [], origins: [] }, serviceWorkers: 'block' });

test('an untrusted proxy identity stays on the gateway sign-in page', async ({ page }) => {
  let meRequests = 0;
  let publicConfigRequests = 0;
  await page.route('**/api/auth/me', async (route) => {
    meRequests += 1;
    await route.fulfill({ status: 401, json: { detail: 'Trusted identity required' } });
  });
  await page.route('**/api/auth/public-config', (route) => {
    publicConfigRequests += 1;
    return route.fulfill({
      status: 200,
      json: {
        demo: false,
        demo_username: '',
        demo_password: '',
        oidc_enabled: false,
        oidc_provider_name: '',
        password_login: false,
        proxy_auth: true,
      },
    });
  });

  await page.goto('/');
  await expect(page.getByText('Sign in through the gateway with an authorized account.')).toBeVisible();
  await expect.poll(() => publicConfigRequests).toBe(1);
  await expect(page.locator('input[type="password"]')).toHaveCount(0);
  await expect.poll(() => meRequests).toBe(1);
});
