import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import ParserSamplesSettings from './ParserSamplesSettings.svelte';

const { list, preference, get, update } = vi.hoisted(() => ({
  list: vi.fn(), preference: vi.fn(), get: vi.fn(), update: vi.fn(),
}));

vi.mock('../api/client', () => ({ parserSamplesApi: { list, preference, get, update, delete: vi.fn(), export: vi.fn() } }));
vi.mock('../lib/i18n', () => ({ t: { subscribe: (fn: (value: (key: string) => string) => void) => { fn((key: string) => key); return () => {}; } } }));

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
});
