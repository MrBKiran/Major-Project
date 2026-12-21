/** Notifications: the owner's inbox, and opening what each one is about. */
import { fireEvent, screen, waitFor } from '@testing-library/react-native';

import { renderWithSession, SESSION } from '@/test/harness';
import Inbox, { ago } from './Inbox';

const mockPush = jest.fn();
jest.mock('expo-router', () => ({ useRouter: () => ({ push: mockPush }) }));

const NOW = new Date().toISOString();
const BOX = () => ({
  unread: 1,
  notifications: [
    { id: 2, kind: 'risk', title: 'Water pump needs attention', body: 'Tap to see why.', vin: 'V1',
      deeplink: 'autosaarthi://evidence', created_at: NOW, read: false },
    { id: 1, kind: 'booking_confirmed', title: 'Service booked', body: 'Western Auto, Pune · Tue 22 Dec, 10:00',
      vin: 'V1', deeplink: 'autosaarthi://book', created_at: NOW, read: true },
  ],
});

function open(routes: Record<string, any> = {}) {
  return renderWithSession(<Inbox />, {
    stored: 'refresh-token-1-xxxxxxxxxxxx',
    routes: { 'POST /api/auth/refresh': () => SESSION(), 'GET /api/me/notifications': BOX, ...routes },
  });
}

beforeEach(() => mockPush.mockReset());

it('lists what the owner was told, with the unread marked', async () => {
  await open();
  expect(await screen.findByLabelText(/^Unread: Water pump needs attention/)).toBeOnTheScreen();
  expect(screen.getByLabelText(/^Service booked\. Western Auto, Pune/)).toBeOnTheScreen();
  expect(screen.getByText('1 unread')).toBeOnTheScreen();
});

it('tapping one marks it read and opens what it is about', async () => {
  const read = jest.fn(() => ({ marked: 1 }));
  await open({ 'POST /api/me/notifications/read': read });
  fireEvent.press(await screen.findByLabelText(/^Unread: Water pump needs attention/));
  await waitFor(() => expect(mockPush).toHaveBeenCalledWith('/evidence'));
  expect(read).toHaveBeenCalledWith(expect.objectContaining({ body: { ids: [2] } }));
});

it('marks everything read at once', async () => {
  const read = jest.fn(() => ({ marked: 1 }));
  await open({ 'POST /api/me/notifications/read': read });
  fireEvent.press(await screen.findByText('Mark all read'));
  await waitFor(() => expect(read).toHaveBeenCalledWith(expect.objectContaining({ body: {} })));
});

it('an empty inbox says what will arrive there', async () => {
  await open({ 'GET /api/me/notifications': () => ({ unread: 0, notifications: [] }) });
  expect(await screen.findByText(/You will hear here when a part needs attention/)).toBeOnTheScreen();
});

it('says how long ago, in words', () => {
  const now = new Date('2026-12-21T12:00:00Z');
  expect(ago('2026-12-21T11:59:40Z', now)).toBe('just now');
  expect(ago('2026-12-21T11:45:00Z', now)).toBe('15 min ago');
  expect(ago('2026-12-21T09:00:00Z', now)).toBe('3 h ago');
});
