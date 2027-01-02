import { render, screen, fireEvent, waitFor } from '@testing-library/svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
const mocks = vi.hoisted(() => ({ list: vi.fn(), create: vi.fn(), update: vi.fn(), regenerate: vi.fn(), revoke: vi.fn(), trips: vi.fn() }));
vi.mock('../api/client', () => ({ calendarSubscriptionsApi: mocks, tripsApi: { list: mocks.trips } }));
vi.mock('../lib/i18n', async () => ({ t: (await import('svelte/store')).readable((key: string, options?: { values?: { name?: string } }) => options?.values?.name ? `${key}: ${options.values.name}` : key) }));
import CalendarSubscriptionsPanel from './CalendarSubscriptionsPanel.svelte';
const item = { id: 1, name: 'Travel', scope: 'trip', trip_id: 'trip-1', event_filters: ['flights'], created_at: '2026-01-01', updated_at: '2026-01-01' };
const copyKey = () => screen.queryAllByText('calendar.copy_https').length ? 'calendar.copy_https' : 'calendar.copy_http';
const originalClipboard = Object.getOwnPropertyDescriptor(navigator, 'clipboard');
function stubClipboard() {
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: vi.fn().mockResolvedValue(undefined) } });
}
describe('CalendarSubscriptionsPanel', () => {
  beforeEach(() => { vi.clearAllMocks(); mocks.list.mockResolvedValue([]); mocks.trips.mockResolvedValue({ trips: [] }); });
  afterEach(() => {
    vi.unstubAllGlobals();
    if (originalClipboard) Object.defineProperty(navigator, 'clipboard', originalClipboard);
    else Reflect.deleteProperty(navigator, 'clipboard');
  });
  it('reveals a newly created URL only until dismissed', async () => {
    mocks.create.mockResolvedValue({ ...item, feed_path: '/api/calendar-feeds/secret/travel.ics' });
    render(CalendarSubscriptionsPanel);
    await screen.findByText('calendar.empty');
    await fireEvent.input(screen.getByLabelText('calendar.name'), { target: { value: 'Travel' } });
    await fireEvent.click(screen.getByText('calendar.create'));
    await waitFor(() => expect(screen.getByLabelText('calendar.url')).toHaveProperty('value', `${window.location.origin}/api/calendar-feeds/secret/travel.ics`));
    await fireEvent.click(screen.getByText('calendar.dismiss'));
    expect(screen.queryByLabelText('calendar.url')).toBeNull();
  });
  it('copies the exact absolute URLs, preserving the current host and port', async () => {
    const path = `/api/calendar-feeds/partiu_cal_${'A'.repeat(43)}/travel.ics`;
    mocks.create.mockResolvedValue({ ...item, feed_path: path });
    stubClipboard();
    render(CalendarSubscriptionsPanel);
    await screen.findByText('calendar.empty');
    await fireEvent.input(screen.getByLabelText('calendar.name'), { target: { value: 'Travel' } });
    await fireEvent.click(screen.getByText('calendar.create'));
    await screen.findByLabelText('calendar.url');
    await fireEvent.click(screen.getAllByText(copyKey()).at(-1)!);
    await waitFor(() => expect(navigator.clipboard.writeText).toHaveBeenLastCalledWith(`${window.location.origin}${path}`));
    await fireEvent.click(screen.getByText('calendar.copy_webcal'));
    await waitFor(() => expect(navigator.clipboard.writeText).toHaveBeenLastCalledWith(`${window.location.origin.replace(/^https?:/, 'webcal:')}${path}`));
  });
  it('shows a manual fallback when the clipboard is unavailable', async () => {
    mocks.create.mockResolvedValue({ ...item, feed_path: '/api/calendar-feeds/token/travel.ics' });
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: vi.fn().mockRejectedValue(new Error('blocked')) } });
    render(CalendarSubscriptionsPanel);
    await screen.findByText('calendar.empty');
    await fireEvent.input(screen.getByLabelText('calendar.name'), { target: { value: 'Travel' } });
    await fireEvent.click(screen.getByText('calendar.create'));
    await screen.findByLabelText('calendar.url');
    await fireEvent.click(screen.getByText(copyKey()));
    await screen.findByText('calendar.copy_failed');
    expect(screen.getByLabelText('calendar.url')).toHaveProperty('value', `${window.location.origin}/api/calendar-feeds/token/travel.ics`);
  });
  it('accepts a pasted current-host URL and copies its Webcal form without an API call', async () => {
    mocks.list.mockResolvedValue([item]);
    stubClipboard();
    render(CalendarSubscriptionsPanel);
    await screen.findByText('Travel');
    await fireEvent.click(screen.getByText(copyKey()));
    const path = `/api/calendar-feeds/partiu_cal_${'B'.repeat(43)}/travel.ics`;
    await fireEvent.input(screen.getByLabelText('calendar.paste_url'), { target: { value: `${window.location.origin}${path}` } });
    await fireEvent.click(screen.getByText('calendar.copy_webcal'));
    await waitFor(() => expect(navigator.clipboard.writeText).toHaveBeenCalledWith(`${window.location.origin.replace(/^https?:/, 'webcal:')}${path}`));
    await fireEvent.input(screen.getByLabelText('calendar.paste_url'), { target: { value: `webcal://${window.location.host}${path}` } });
    await fireEvent.click(screen.getAllByText(copyKey()).at(-1)!);
    await waitFor(() => expect(navigator.clipboard.writeText).toHaveBeenLastCalledWith(`https://${window.location.host}${path}`));
    expect(mocks.regenerate).not.toHaveBeenCalled();
    expect(mocks.update).not.toHaveBeenCalled();
  });
  it.each([
    'https://other.example/api/calendar-feeds/partiu_cal_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA/travel.ics',
    `${window.location.origin}/api/calendar-feeds/partiu_cal_${'A'.repeat(43)}/travel.ics?x=1`,
    `${window.location.origin}/api/calendar-feeds/not-a-token/travel.ics`,
  ])('rejects an invalid pasted URL without copying or mutating (%s)', async (url) => {
    mocks.list.mockResolvedValue([item]);
    stubClipboard();
    render(CalendarSubscriptionsPanel);
    await screen.findByText('Travel');
    await fireEvent.click(screen.getByText(copyKey()));
    await fireEvent.input(screen.getByLabelText('calendar.paste_url'), { target: { value: url } });
    await fireEvent.click(screen.getByText('calendar.copy_webcal'));
    await screen.findByRole('alert');
    expect(navigator.clipboard.writeText).not.toHaveBeenCalled();
    expect(mocks.regenerate).not.toHaveBeenCalled();
  });
  it('creates with all default filters enabled except the hotel stay banner', async () => {
    mocks.create.mockImplementation(async (body) => ({ ...item, ...body, feed_path: '/api/calendar-feeds/token/travel.ics' }));
    render(CalendarSubscriptionsPanel);
    await screen.findByText('calendar.empty');
    await fireEvent.input(screen.getByLabelText('calendar.name'), { target: { value: 'Travel' } });
    await fireEvent.click(screen.getByText('calendar.create'));
    await waitFor(() => expect(mocks.create).toHaveBeenCalledWith(expect.objectContaining({ event_filters: ['flights', 'stays', 'segments', 'car_rentals', 'booked_items', 'completed_items', 'trip_overview'] })));
    expect(mocks.create).toHaveBeenCalledWith(expect.objectContaining({ event_filters: expect.not.arrayContaining(['stay_banners']) }));
  });

  it('preserves an explicitly empty filter selection while editing', async () => {
    mocks.list.mockResolvedValue([{ ...item, event_filters: [] }]);
    mocks.update.mockImplementation(async (_id, body) => ({ ...item, ...body }));
    render(CalendarSubscriptionsPanel);
    await screen.findByText('Travel');
    await fireEvent.click(screen.getByText('calendar.edit'));
    expect(Array.from(document.querySelectorAll<HTMLInputElement>('.calendar-subscriptions-panel input[type="checkbox"]')).every(input => !input.checked)).toBe(true);
    await fireEvent.click(screen.getByText('calendar.save'));
    await waitFor(() => expect(mocks.update).toHaveBeenCalledWith(1, expect.objectContaining({ event_filters: [] })));
  });

  it('keeps subscriptions usable when trip loading fails', async () => {
    mocks.list.mockResolvedValue([item]);
    mocks.trips.mockRejectedValue(new Error('trips unavailable'));
    mocks.revoke.mockResolvedValue(null);
    vi.stubGlobal('confirm', () => true);
    render(CalendarSubscriptionsPanel);
    await screen.findByText('Travel');
    expect(document.querySelector('.calendar-subscription-row')?.textContent).toContain('calendar.unavailable');
    expect(screen.queryByText('calendar.revoke')).toBeNull();
    expect(screen.getByLabelText('calendar.name')).toBeTruthy();
    await fireEvent.click(screen.getByText('calendar.more_actions'));
    await fireEvent.click(screen.getByText('calendar.revoke'));
    await waitFor(() => expect(mocks.revoke).toHaveBeenCalledWith(1));
  });
  it('edits, rotates and revokes a subscription', async () => {
    mocks.list.mockResolvedValue([item]); mocks.update.mockResolvedValue({ ...item, name: 'Changed' });
    mocks.regenerate.mockResolvedValue({ ...item, name: 'Changed', feed_path: '/api/calendar-feeds/new/travel.ics' });
    mocks.revoke.mockResolvedValue(null); vi.stubGlobal('confirm', () => true);
    render(CalendarSubscriptionsPanel);
    await screen.findByText('Travel');
    await fireEvent.click(screen.getByText('calendar.edit'));
    await fireEvent.input(screen.getByLabelText('calendar.name'), { target: { value: 'Changed' } });
    const scope = screen.getByLabelText('calendar.scope') as HTMLSelectElement;
    for (const option of Array.from(scope.options)) option.selected = option.value === 'owned';
    await fireEvent.change(scope);
    await fireEvent.click(screen.getByText('calendar.save'));
    await waitFor(() => expect(mocks.update).toHaveBeenCalledWith(1, expect.objectContaining({ name: 'Changed', scope: 'owned', event_filters: ['flights'] })));
    await fireEvent.click(screen.getByText('calendar.more_actions'));
    await fireEvent.click(screen.getByText('calendar.rotate'));
    await screen.findByLabelText('calendar.url');
    await fireEvent.click(screen.getByText('calendar.more_actions'));
    await fireEvent.click(screen.getByText('calendar.revoke'));
    await waitFor(() => expect(screen.queryByLabelText('calendar.url')).toBeNull());
    expect(mocks.revoke).toHaveBeenCalledWith(1); vi.unstubAllGlobals();
  });
  it('closes More actions and preserves data when either native confirmation is cancelled', async () => {
    mocks.list.mockResolvedValue([item]);
    const confirmMock = vi.fn(() => false);
    vi.stubGlobal('confirm', confirmMock);
    render(CalendarSubscriptionsPanel);
    await screen.findByText('Travel');
    const more = screen.getByText('calendar.more_actions');
    await fireEvent.click(more);
    await fireEvent.click(screen.getByText('calendar.rotate'));
    expect(mocks.regenerate).not.toHaveBeenCalled();
    expect(screen.queryByText('calendar.rotate')).toBeNull();
    expect(screen.getByText('Travel')).toBeTruthy();
    await fireEvent.click(more);
    await fireEvent.click(screen.getByText('calendar.revoke'));
    expect(mocks.revoke).not.toHaveBeenCalled();
    expect(screen.queryByText('calendar.revoke')).toBeNull();
    expect(screen.getByText('Travel')).toBeTruthy();
    expect(confirmMock).toHaveBeenCalledTimes(2);
    expect(confirmMock).toHaveBeenNthCalledWith(1, expect.stringContaining('Travel'));
    expect(confirmMock).toHaveBeenNthCalledWith(2, expect.stringContaining('Travel'));
  });

  it('keeps the existing revealed URL and copy status while rotation is pending or fails', async () => {
    let rejectRotation!: (reason: Error) => void;
    mocks.list.mockResolvedValue([item]);
    mocks.regenerate.mockImplementation(() => new Promise((_resolve, reject) => { rejectRotation = reject; }));
    vi.stubGlobal('confirm', () => true);
    stubClipboard();
    const view = render(CalendarSubscriptionsPanel);
    await screen.findByText('Travel');

    // Reveal an existing URL, then establish a successful copy status.
    mocks.create.mockResolvedValue({ ...item, id: 2, feed_path: '/api/calendar-feeds/old/travel.ics' });
    await fireEvent.input(screen.getByLabelText('calendar.name'), { target: { value: 'New feed' } });
    await fireEvent.click(screen.getByText('calendar.create'));
    const url = `${window.location.origin}/api/calendar-feeds/old/travel.ics`;
    await waitFor(() => expect(screen.getByLabelText('calendar.url')).toHaveProperty('value', url));
    await fireEvent.click(screen.getAllByText(copyKey())[0]);
    await screen.findByText('calendar.copied');

    await fireEvent.click(screen.getAllByText('calendar.more_actions')[1]);
    await fireEvent.click(screen.getByText('calendar.rotate'));
    expect(mocks.regenerate).toHaveBeenCalledWith(1);
    expect(screen.getByLabelText('calendar.url')).toHaveProperty('value', url);
    expect(screen.getByText('calendar.copied')).toBeTruthy();
    rejectRotation(new Error('rotation failed'));
    await screen.findByText('rotation failed');
    expect(screen.getByLabelText('calendar.url')).toHaveProperty('value', url);
    expect(screen.getByText('calendar.copied')).toBeTruthy();

    view.unmount();
  });

  it('replaces the revealed URL and clears copy status after successful rotation', async () => {
    mocks.list.mockResolvedValue([item]);
    mocks.create.mockResolvedValue({ ...item, id: 2, feed_path: '/api/calendar-feeds/old/travel.ics' });
    mocks.regenerate.mockResolvedValue({ ...item, feed_path: '/api/calendar-feeds/new/travel.ics' });
    vi.stubGlobal('confirm', () => true);
    stubClipboard();
    render(CalendarSubscriptionsPanel);
    await screen.findByText('Travel');
    await fireEvent.input(screen.getByLabelText('calendar.name'), { target: { value: 'New feed' } });
    await fireEvent.click(screen.getByText('calendar.create'));
    await screen.findByLabelText('calendar.url');
    await fireEvent.click(screen.getAllByText(copyKey())[0]);
    await screen.findByText('calendar.copied');
    await fireEvent.click(screen.getAllByText('calendar.more_actions')[1]);
    await fireEvent.click(screen.getByText('calendar.rotate'));
    expect(mocks.regenerate).toHaveBeenCalledWith(1);
    await waitFor(() => expect(screen.getByLabelText('calendar.url')).toHaveProperty('value', `${window.location.origin}/api/calendar-feeds/new/travel.ics`));
    expect(screen.queryByText('calendar.copied')).toBeNull();
  });

  it('does not apply a pending clipboard result to a rotated URL', async () => {
    let finishCopy!: () => void;
    mocks.list.mockResolvedValue([item]);
    mocks.create.mockResolvedValue({ ...item, id: 2, feed_path: '/api/calendar-feeds/old/travel.ics' });
    mocks.regenerate.mockResolvedValue({ ...item, feed_path: '/api/calendar-feeds/new/travel.ics' });
    vi.stubGlobal('confirm', () => true);
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: vi.fn(() => new Promise<void>(resolve => { finishCopy = resolve; })) } });
    render(CalendarSubscriptionsPanel);
    await screen.findByText('Travel');
    await fireEvent.input(screen.getByLabelText('calendar.name'), { target: { value: 'New feed' } });
    await fireEvent.click(screen.getByText('calendar.create'));
    await screen.findByLabelText('calendar.url');
    await fireEvent.click(screen.getAllByText(copyKey())[0]);
    await fireEvent.click(screen.getAllByText('calendar.more_actions')[1]);
    await fireEvent.click(screen.getByText('calendar.rotate'));
    await waitFor(() => expect(screen.getByLabelText('calendar.url')).toHaveValue(`${window.location.origin}/api/calendar-feeds/new/travel.ics`));
    finishCopy();
    await Promise.resolve();
    expect(screen.queryByText('calendar.copied')).toBeNull();
  });

  it('disables edit controls while a save is pending so newer drafts cannot be discarded', async () => {
    let resolveUpdate!: (value: typeof item) => void;
    mocks.list.mockResolvedValue([item]);
    mocks.update.mockImplementation(() => new Promise(resolve => { resolveUpdate = resolve; }));
    render(CalendarSubscriptionsPanel);
    await screen.findByText('Travel');
    await fireEvent.click(screen.getByText('calendar.edit'));
    const nameInput = screen.getByLabelText('calendar.name') as HTMLInputElement;
    await fireEvent.input(nameInput, { target: { value: 'Changed' } });
    await fireEvent.click(screen.getByText('calendar.save'));
    expect(nameInput.disabled).toBe(true);
    expect(screen.getByLabelText('calendar.scope')).toBeDisabled();
    expect(screen.getByText('calendar.cancel')).toBeDisabled();
    expect(mocks.update).toHaveBeenCalledWith(1, expect.objectContaining({ name: 'Changed' }));
    resolveUpdate({ ...item, name: 'Changed' });
    await waitFor(() => expect(screen.getByLabelText('calendar.name')).toHaveValue(''));
  });
});
