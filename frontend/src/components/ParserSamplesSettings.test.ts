import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import ParserSamplesSettings from './ParserSamplesSettings.svelte';

const { list, preference, get, update } = vi.hoisted(() => ({
  list: vi.fn(), preference: vi.fn(), get: vi.fn(), update: vi.fn(),
}));

vi.mock('../api/client', () => ({ parserSamplesApi: { list, preference, get, update, delete: vi.fn(), export: vi.fn() } }));
vi.mock('../lib/i18n', () => ({ t: { subscribe: (fn: (value: (key: string, options?: { values?: Record<string, unknown> }) => string) => void) => { fn((key: string, options) => `${key} ${Object.values(options?.values ?? {}).join(' · ')}`); return () => {}; } } }));

describe('ParserSamplesSettings', () => {
  beforeEach(() => {
    list.mockReset().mockResolvedValue({ available: true, enabled: false, items: [] });
    preference.mockReset().mockResolvedValue({ available: true, enabled: true });
    get.mockReset().mockResolvedValue({ id: 'one', source: 'sync', status: 'pending', metadata: {}, expected: null, preview: 'safe preview' });
    update.mockReset().mockResolvedValue({ ok: true });
  });

  it('lets the user opt in and edit expected results before approval', async () => {
    render(ParserSamplesSettings);
    const checkbox = await screen.findByRole('checkbox');
    await fireEvent.click(checkbox);
    expect(preference).toHaveBeenCalledWith(true);
    await waitFor(() => expect(list).toHaveBeenCalled());
    const filter = screen.getByLabelText('settings.parser_samples_filter');
    await fireEvent.change(filter, { target: { value: 'pending' } });
    await waitFor(() => expect(list).toHaveBeenLastCalledWith('pending'));
  });

  it('shows archive metadata and disables approval for incomplete samples', async () => {
    list.mockResolvedValue({ available: true, enabled: true, items: [{ id: 'one', source: 'sync', status: 'incomplete', metadata: { booking_type: 'flight', language: 'en', parser_version: '41' }, expected: null, created_at: '2026-01-01' }] });
    get.mockResolvedValue({ id: 'one', source: 'sync', status: 'incomplete', metadata: { parser_version: '41', anonymization_version: '1', native_outcome: 'incomplete_attachment', sender_domain: 'airline.example', incomplete: true }, expected: null, preview: 'safe preview' });
    render(ParserSamplesSettings);
    await fireEvent.click(await screen.findByRole('button', { name: /sync · flight · en · incomplete/i }));
    expect(await screen.findByText('settings.parser_samples_metadata 41 · 1 · incomplete_attachment · airline.example')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'settings.parser_samples_approve' })).toBeDisabled();
  });
});
