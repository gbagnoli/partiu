/** API integration for importing native restaurant and concert confirmations. */

import { expect, test, type APIRequestContext } from '@playwright/test';
import { ACCOUNTS } from './support/accounts';

const USER = ACCOUNTS.plannerConfirmationsUser.username;
const PASS = ACCOUNTS.plannerConfirmationsUser.password;

function eml(from: string, subject: string, body: string): Buffer {
  return Buffer.from([
    `From: ${from}`,
    'To: traveler@example.test',
    `Subject: ${subject}`,
    'Date: Tue, 1 Feb 2031 09:00:00 +0000',
    `Message-ID: <${subject.replace(/[^a-z0-9]/gi, '').toLowerCase()}@example.test>`,
    'MIME-Version: 1.0',
    'Content-Type: text/plain; charset=utf-8',
    '',
    body,
    '',
  ].join('\r\n'));
}

const RESTAURANT = eml(
  'reservations@opentable.com',
  'Your reservation confirmation for E2E Garden Table',
  `Reservation confirmed\nE2E Garden Table\nTable for 2 on Thursday, November 20, 2031 at 5:25 pm\nCancel`,
);

const CONCERT = eml(
  'orders@ticketweb.com',
  "Confirmed - you're going to E2E Lantern Trio!",
  `Thank you for your purchase!\nALL SALES ARE FINAL.\nE2E Lantern Trio\n` +
    `Fri Nov 21, 2031 - Fri Nov 21, 2031\n6:55 PM (Doors @ 6:25 PM)\n` +
    `(Time displayed is local to the venue)\nAGE: All Ages\nE2E River Room\nVenue Directions\n` +
    `1 General Admission $20.00\nSubtotal $20.00\nService Fee $2.00\nTotal Payment $22.00`,
);

async function upload(ctx: APIRequestContext, name: string, buffer: Buffer) {
  return ctx.post('/api/sync/upload-eml', {
    multipart: { files: { name, mimeType: 'message/rfc822', buffer } },
  });
}

test('imports OpenTable and TicketWeb bookings into a covering trip once', async ({ request }) => {
  const loginRes = await request.post('/api/auth/login', { data: { username: USER, password: PASS } });
  expect(loginRes.ok(), 'global setup should have created the dedicated account').toBeTruthy();
  const tripRes = await request.post('/api/trips', {
    data: { name: 'E2E confirmation imports', start_date: '2031-11-19', end_date: '2031-11-23' },
  });
  expect(tripRes.status()).toBe(201);
  const trip = await tripRes.json();
  expect(trip.name).toBe('E2E confirmation imports');
  expect(trip.id).toBeTruthy();
  const tripId = trip.id as string;

  for (const [filename, message] of [['restaurant.eml', RESTAURANT], ['concert.eml', CONCERT]] as const) {
    const res = await upload(request, filename, message);
    expect(res.ok()).toBeTruthy();
    expect((await res.json()).bookings_created).toBe(1);
  }

  const firstPlanRes = await request.get(`/api/trips/${tripId}/plan`);
  expect(firstPlanRes.ok()).toBeTruthy();
  const firstItems = (await firstPlanRes.json()).items as Array<{
    title: string; date: string; time: string | null; status: string; place_name: string | null;
  }>;
  expect(firstItems).toHaveLength(2);
  expect(firstItems.map(({ title, date, time, status }) => ({ title, date, time, status }))).toEqual([
    { title: 'E2E Garden Table', date: '2031-11-20', time: '17:25', status: 'booked' },
    { title: 'E2E Lantern Trio', date: '2031-11-21', time: '18:55', status: 'booked' },
  ]);
  expect(firstItems.find((item) => item.title === 'E2E Lantern Trio')?.place_name).toBe('E2E River Room');

  const restaurantAgain = await upload(request, 'restaurant-again.eml', RESTAURANT);
  expect(restaurantAgain.ok()).toBeTruthy();
  expect((await restaurantAgain.json()).bookings_created).toBe(0);
  const concertAgain = await upload(request, 'concert-again.eml', CONCERT);
  expect(concertAgain.ok()).toBeTruthy();
  expect((await concertAgain.json()).bookings_created).toBe(0);
  const secondPlanRes = await request.get(`/api/trips/${tripId}/plan`);
  expect(secondPlanRes.ok()).toBeTruthy();
  expect((await secondPlanRes.json()).items).toHaveLength(2);
});
