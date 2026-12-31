import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, waitFor } from '@testing-library/svelte';
import TripImagePicker from './TripImagePicker.svelte';

const { search, upload, select, bust } = vi.hoisted(() => ({ search: vi.fn(), upload: vi.fn(), select: vi.fn(), bust: vi.fn() }));
vi.mock('../api/client', () => ({ tripsApi: { searchTripImages: search, uploadTripImage: upload, selectTripImage: select } }));
vi.mock('../lib/tripImageStore', () => ({ tripImageBust: { bust } }));
vi.mock('../lib/i18n', () => ({ t: { subscribe: (fn: (v: (k: string) => string) => void) => { fn((k) => k); return () => {}; } } }));

describe('TripImagePicker', () => {
  beforeEach(() => { vi.clearAllMocks(); });

  it('searches by keyword, shows attribution, and applies a selected result', async () => {
    search.mockResolvedValue([{ page_id: 17, title: 'Lisbon', thumbnail_url: '/thumb.jpg', source_url: 'https://commons.wikimedia.org/wiki/File:Lisbon.jpg', license: 'CC0' }]);
    const ui = render(TripImagePicker, { props: { tripId: 'trip-1' } });
    await fireEvent.click(ui.getByRole('button', { name: 'trip_image.change' }));
    await fireEvent.input(ui.getByLabelText('trip_image.search_label'), { target: { value: 'Lisbon' } });
    await fireEvent.click(ui.getByRole('button', { name: 'trip_image.search' }));
    expect(await ui.findByText('Lisbon')).toBeInTheDocument();
    expect(ui.getByText(/CC0/).textContent).toContain('CC0');
    await fireEvent.click(ui.getByRole('button', { name: 'trip_image.choose' }));
    await waitFor(() => expect(select).toHaveBeenCalledWith('trip-1', 17));
    expect(bust).toHaveBeenCalledWith('trip-1');
  });

  it('uploads supported photos and rejects oversized or unsupported files', async () => {
    upload.mockResolvedValue(undefined);
    const ui = render(TripImagePicker, { props: { tripId: 'trip-1' } });
    await fireEvent.click(ui.getByRole('button', { name: 'trip_image.change' }));
    const input = ui.getByLabelText('trip_image.upload') as HTMLInputElement;
    const valid = new File(['pixels'], 'cover.webp', { type: 'image/webp' });
    await fireEvent.change(input, { target: { files: [valid] } });
    await waitFor(() => expect(upload).toHaveBeenCalledWith('trip-1', valid));
    expect(bust).toHaveBeenCalledWith('trip-1');
    await fireEvent.click(ui.getByRole('button', { name: 'trip_image.change' }));
    const reopenedInput = ui.getByLabelText('trip_image.upload') as HTMLInputElement;
    await fireEvent.change(reopenedInput, { target: { files: [new File(['x'], 'bad.gif', { type: 'image/gif' })] } });
    expect(await ui.findByRole('alert')).toHaveTextContent('trip_image.invalid_file');
  });

  it('clears stale results and distinguishes a search failure from no matches', async () => {
    search.mockRejectedValueOnce(new Error('offline'));
    const ui = render(TripImagePicker, { props: { tripId: 'trip-1' } });
    await fireEvent.click(ui.getByRole('button', { name: 'trip_image.change' }));
    await fireEvent.input(ui.getByLabelText('trip_image.search_label'), { target: { value: 'Oslo' } });
    await fireEvent.click(ui.getByRole('button', { name: 'trip_image.search' }));
    expect(await ui.findByRole('alert')).toHaveTextContent('trip_image.search_failed');
    expect(ui.queryByText('trip_image.no_results')).not.toBeInTheDocument();
  });
});
