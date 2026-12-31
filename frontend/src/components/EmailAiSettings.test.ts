import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import EmailAiSettings from './EmailAiSettings.svelte';

const { get, update, test } = vi.hoisted(() => ({ get: vi.fn(), update: vi.fn(), test: vi.fn() }));
vi.mock('../api/client', () => ({ emailAiSettingsApi: { get, update, test } }));
vi.mock('../lib/i18n', () => ({ t: { subscribe: (fn: (value: (key: string) => string) => void) => { fn((key: string) => key); return () => {}; } } }));

const status = {
  configured: true, available: true, consent: true, mode: 'manual', provider: 'openai-compatible', model: 'test-model',
  daily_limit: 20, calls_today: 2, input_tokens: 31, output_tokens: 8, successes: 2, failures: 0,
};

describe('EmailAiSettings', () => {
  beforeEach(() => {
    get.mockReset().mockResolvedValue(status);
    update.mockReset().mockResolvedValue(status);
    test.mockReset().mockResolvedValue({ outcome: 'extracted', input_tokens: 4, output_tokens: 1, calls_today: 3, daily_limit: 20 });
  });

  it('shows safe usage diagnostics and never tests without confirmation', async () => {
    window.confirm = vi.fn().mockReturnValue(false);
    const confirm = window.confirm as ReturnType<typeof vi.fn>;
    render(EmailAiSettings);
    expect(await screen.findByText('test-model')).toBeTruthy();
    expect(screen.getByText('31', { exact: false })).toBeTruthy();
    await fireEvent.click(screen.getByRole('button', { name: 'settings.email_ai_test' }));
    expect(confirm).toHaveBeenCalled();
    expect(test).not.toHaveBeenCalled();
    confirm.mockReturnValue(true);
    await fireEvent.click(screen.getByRole('button', { name: 'settings.email_ai_test' }));
    await waitFor(() => expect(test).toHaveBeenCalledWith(true));
    expect(await screen.findByRole('status')).toBeTruthy();
  });
});
