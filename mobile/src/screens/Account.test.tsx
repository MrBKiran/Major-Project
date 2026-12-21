/** Account: who is signed in, whether notifications reach this phone, and signing out. */

import { fireEvent, screen, waitFor } from '@testing-library/react-native';

import { PushStatusContext } from '@/lib/push-status';
import { renderWithSession, SESSION } from '@/test/harness';

import Account from './Account';

const mockPush = jest.fn();
jest.mock('expo-router', () => ({ useRouter: () => ({ push: mockPush }) }));

const status = () => screen.getByTestId('status').props.children;

const PROFILE = {
  name: 'Ramesh Pawar', needs_name: false, phone: '+919811820044', email: null, language: 'english',
  preferred_centre: null, consent_push: true, consent_voice: false,
};
const CARS = [
  { vin: 'MA3FJEB1S00123456', registration_no: 'MH12AB1234', make: 'Maruti Suzuki', model: 'Swift', variant: null, added_by_you: true },
  { vin: 'MH12AB1001XXXXXXX', registration_no: null, make: 'Mahindra', model: 'Bolero', variant: null, added_by_you: false },
];

async function open(push?: 'registered' | 'denied' | 'unavailable', routes: Record<string, any> = {}) {
  const ui = push ? <PushStatusContext.Provider value={push}><Account /></PushStatusContext.Provider> : <Account />;
  return renderWithSession(ui, {
    stored: 'refresh-token-1-xxxxxxxxxxxx',
    routes: {
      'POST /api/auth/refresh': () => SESSION(),
      'POST /api/auth/logout': () => ({ revoked: true, scope: 'all_sessions' }),
      'GET /api/me/profile': () => PROFILE,
      'GET /api/me/cars': () => ({ cars: CARS }),
      'GET /api/me/notifications': () => ({ unread: 2, notifications: [] }),
      ...routes,
    },
  });
}

it('says who is signed in', async () => {
  await open();
  expect(await screen.findByText('Ramesh Pawar')).toBeOnTheScreen();
  expect(screen.getByText('ramesh.pawar@example.in')).toBeOnTheScreen();
});

it.each([
  ['registered', /notifications are on/i],
  ['denied', /turned off in your phone’s settings/i],
  ['unavailable', /not available in this build/i],
] as const)('says whether notifications reach this phone (%s)', async (push, text) => {
  await open(push);
  expect(await screen.findByText(text)).toBeOnTheScreen();
});

it('signs out everywhere, and says so before doing it', async () => {
  const { server } = await open();
  await waitFor(() => expect(status()).toBe('signedIn'));
  expect(screen.getByText(/signs you out on every device/i)).toBeOnTheScreen();
  await fireEvent.press(screen.getByRole('button', { name: 'Sign out' }));
  await waitFor(() => expect(status()).toBe('signedOut'));
  expect(server.calls.some((c) => c.path === '/api/auth/logout')).toBe(true);
});

it('lists the owner’s cars and offers to remove only the ones they added', async () => {
  await open();
  expect(await screen.findByText('Maruti Suzuki Swift')).toBeOnTheScreen();
  expect(screen.getByRole('button', { name: 'Remove Swift' })).toBeOnTheScreen();
  expect(screen.queryByRole('button', { name: 'Remove Bolero' })).toBeNull();
  expect(screen.getByText(/registered by your service centre/i)).toBeOnTheScreen();
});

it('saves the owner’s details', async () => {
  const { server } = await open(undefined, {
    'PATCH /api/me/profile': (call: any) => ({ ...PROFILE, ...call.body }),
  });
  await fireEvent.changeText(await screen.findByLabelText('Name'), 'Ramesh P.');
  await fireEvent.press(screen.getByRole('button', { name: 'Save details' }));
  expect(await screen.findByText('Saved.')).toBeOnTheScreen();
  const patch = server.calls.find((c) => c.method === 'PATCH');
  expect(patch?.body).toMatchObject({ name: 'Ramesh P.', consent_push: true, consent_voice: false });
});

it('deletes the account only after the phrase is typed, then signs out', async () => {
  const { server } = await open(undefined, { 'POST /api/me/delete': () => ({ deleted: true }) });
  await waitFor(() => expect(status()).toBe('signedIn'));
  await fireEvent.press(await screen.findByRole('button', { name: 'Delete account' }));
  const go = screen.getByRole('button', { name: 'Delete my account' });
  expect(go).toBeDisabled();
  await fireEvent.changeText(screen.getByLabelText(/to confirm/), 'delete my account');
  await fireEvent.press(screen.getByRole('button', { name: 'Delete my account' }));
  await waitFor(() => expect(status()).toBe('signedOut'));
  expect(server.calls.find((c) => c.path === '/api/me/delete')?.body).toEqual({ confirm: 'delete my account' });
});

it('never shows the placeholder email of an owner who signed up with their number', async () => {
  await renderWithSession(<Account />, {
    stored: 'refresh-token-1-xxxxxxxxxxxx',
    routes: {
      'POST /api/auth/refresh': () => SESSION(1, { user_id: 'USR-ph1', email: '+919811820044@phone.autosaarthi.invalid', full_name: 'New owner', role: 'vehicle_owner', scope_kind: 'owned' }),
      'GET /api/me/profile': () => ({ ...PROFILE, name: 'New owner', needs_name: true }),
      'GET /api/me/cars': () => ({ cars: [] }),
    },
  });
  expect(await screen.findByText(/cannot be changed here/)).toBeOnTheScreen();
  expect(screen.queryByText(/phone\.autosaarthi\.invalid/)).toBeNull();
});

it('opens the notifications kept in the app, saying how many are unread', async () => {
  await open('registered');
  fireEvent.press(await screen.findByText('See notifications (2 unread)'));
  expect(mockPush).toHaveBeenCalledWith('/inbox');
});

