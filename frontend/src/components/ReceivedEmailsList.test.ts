import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, waitFor } from '@testing-library/svelte';
import { writable } from 'svelte/store';
import ReceivedEmailsList from './ReceivedEmailsList.svelte';

vi.mock('../api/client', () => ({ receivedEmailsApi: { dismiss: vi.fn().mockResolvedValue(null) } }));
vi.mock('../lib/i18n', () => ({
  t: { subscribe: (fn: (value: (key: string) => string) => void) => { fn((key) => key); return () => {}; } },
  locale: writable('en'),
}));

const email = {
  message_id: '<msg-1>', subject: 'Ticket', sender: 'Airline <mail@example.test>',
  email_date: '2026-03-01T10:00:00', received_at: '2026-03-01T10:00:00',
  outcome: 'review' as const, reason: 'incomplete_legs' as const, detail: 'TP100',
  trip_id: null, trip_name: null, seen: true,
};

describe('ReceivedEmailsList recovery actions', () => {
  it('links incomplete mail to review and reports metadata without a body', async () => {
    const onreport = vi.fn();
    const view = render(ReceivedEmailsList, { props: { items: [email], onreport } });
    expect(view.getByRole('link', { name: /received.review_action/ })).toHaveAttribute('href', '#/review-emails');
    await fireEvent.click(view.getByRole('button', { name: 'received.report_incomplete' }));
    expect(onreport).toHaveBeenCalledWith('<msg-1>');
  });

  it('passes only the selected .eml file to the caller for reupload', async () => {
    const onreupload = vi.fn();
    const view = render(ReceivedEmailsList, { props: { items: [email], onreupload } });
    const file = new File(['From: a@example.test\n\nbooking'], 'booking.eml', { type: 'message/rfc822' });
    await fireEvent.change(view.getByLabelText('received.reupload'), { target: { files: [file] } });
    await waitFor(() => expect(onreupload).toHaveBeenCalledWith('<msg-1>', file));
  });

  it('passes a separately selected .eml file to manual AI review', async () => {
    const onmanualreview = vi.fn();
    const view = render(ReceivedEmailsList, { props: { items: [email], onmanualreview } });
    const file = new File(['From: a@example.test\n\npartial booking'], 'partial.eml', { type: 'message/rfc822' });
    await fireEvent.change(view.getByLabelText('received.review_with_ai'), { target: { files: [file] } });
    await waitFor(() => expect(onmanualreview).toHaveBeenCalledWith('<msg-1>', file));
  });
});
