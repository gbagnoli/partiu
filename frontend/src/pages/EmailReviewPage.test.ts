import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, waitFor } from '@testing-library/svelte';
import { writable } from 'svelte/store';
import EmailReviewPage from './EmailReviewPage.svelte';

const { list, extract, importReservations, tripsList, tripsCreate, draft } = vi.hoisted(() => ({
  list: vi.fn(), extract: vi.fn(), importReservations: vi.fn(),
  tripsList: vi.fn(), tripsCreate: vi.fn(), draft: vi.fn(),
}));

vi.mock('../api/client', () => ({
  emailReviewApi: {
    list, extract, importReservations, draft,
    importLegs: vi.fn(), dismiss: vi.fn(), ignoreSender: vi.fn(),
  },
  tripsApi: { list: tripsList, create: tripsCreate },
  ApiError: class ApiError extends Error {},
}));
vi.mock('../lib/i18n', () => ({
  t: { subscribe: (fn: (value: (key: string) => string) => void) => { fn((key) => key); return () => {}; } },
  locale: writable('en'),
}));
vi.mock('../lib/toastStore', () => ({ toasts: { show: vi.fn() } }));

const candidate = {
  id: 'candidate-1', sender: 'Airline <mail@example.test>', subject: 'Trip booking',
  email_date: '2026-03-01T10:00:00', booking_reference: 'PNR123',
  hints: { flight_numbers: [], airports: [], dates: [], times: [], booking_reference: 'PNR123', excerpt: [] },
};
const flight = {
  type: 'flight' as const, booking_reference: 'PNR123', flight_number: 'XY123',
  departure_airport: 'MAD', arrival_airport: 'LIS', departure_time: '2026-03-10T09:00',
  arrival_time: '2026-03-10T10:00', seat: null, cabin: null, airline: null,
};
const stay = {
  type: 'stay' as const, booking_reference: 'PNR123', name: 'Hotel Lisboa',
  check_in: '2026-03-10T15:00', check_out: '2026-03-12T10:00', address: 'Lisbon', country_code: 'PT',
};

describe('EmailReviewPage structured booking review', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    list.mockResolvedValue({ items: [candidate], ai_available: false, structured_ai_available: true, ai_consent: true, ai_mode: 'manual' });
    extract.mockResolvedValue({ outcome: 'extracted', reservations: [flight, stay], warnings: ['Check the times'], retryable: false });
    tripsList.mockResolvedValue({ trips: [{ id: 'trip-1', name: 'Portugal', start_date: '2026-03-09', end_date: '2026-03-13' }] });
    tripsCreate.mockResolvedValue({ id: 'trip-new' });
    importReservations.mockResolvedValue({ flight_ids: ['flight-1'], stay_ids: ['stay-1'], trip_ids: ['trip-1'] });
  });

  it('extracts mixed reservations and imports only individually selected cards', async () => {
    const view = render(EmailReviewPage);
    await waitFor(() => expect(view.getByTestId('structured-extract')).toBeInTheDocument());
    await fireEvent.click(view.getByTestId('structured-extract'));
    await waitFor(() => expect(view.getAllByTestId('reservation-card')).toHaveLength(2));
    expect(view.getByTestId('structured-warnings').textContent).toContain('Check the times');

    const [flightSelected, staySelected] = view.getAllByRole('checkbox');
    await fireEvent.click(staySelected);
    await fireEvent.click(view.getByText('review.import_selected'));
    await waitFor(() => expect(importReservations).toHaveBeenCalled());
    expect(importReservations.mock.calls[0][1]).toEqual([flight]);
    expect(importReservations.mock.calls[0][2]).toBe('trip-1');
    expect(flightSelected).toBeChecked();
  });

  it('suggests a trip for stays and supports creating a trip explicitly', async () => {
    const view = render(EmailReviewPage);
    await waitFor(() => expect(view.getByTestId('structured-extract')).toBeInTheDocument());
    await fireEvent.click(view.getByTestId('structured-extract'));
    await waitFor(() => expect(view.getByText('Portugal · 2026-03-09')).toBeInTheDocument());
    await fireEvent.click(view.getByText('review.trip_create'));
    await waitFor(() => expect(tripsCreate).toHaveBeenCalled());
    await fireEvent.click(view.getByText('review.import_selected'));
    await waitFor(() => expect(importReservations).toHaveBeenCalledWith(
      'candidate-1', [flight, stay], 'trip-new', false,
    ));
  });

  it('keeps the existing flight-only manual form when structured AI is unavailable', async () => {
    list.mockResolvedValue({ items: [candidate], ai_available: false, structured_ai_available: false });
    const view = render(EmailReviewPage);
    await waitFor(() => expect(view.getByText('review.create')).toBeInTheDocument());
    await fireEvent.click(view.getByText('review.create'));
    expect(view.getByLabelText('review.flight_number')).toBeInTheDocument();
  });
});
