/** Adding a car: the form a new owner sees first, and the Account screen's "Add a car". */

import { fireEvent, screen, waitFor } from '@testing-library/react-native';

import { renderWithSession, reply, SESSION } from '@/test/harness';

import AddCar from './AddCar';

async function open(answer: () => unknown) {
  const onAdded = jest.fn();
  const utils = await renderWithSession(<AddCar onAdded={onAdded} />, {
    stored: 'refresh-token-1-xxxxxxxxxxxx',
    routes: { 'POST /api/auth/refresh': () => SESSION(), 'POST /api/me/cars': answer },
  });
  return { ...utils, onAdded };
}

async function fill() {
  await fireEvent.changeText(await screen.findByLabelText('VIN'), 'MA3FJEB1S00123456');
  await fireEvent.changeText(screen.getByLabelText('Make'), 'Tata');
  await fireEvent.changeText(screen.getByLabelText('Model'), 'Nexon');
  await fireEvent.changeText(screen.getByLabelText('Year'), '2022');
}

it('cannot be sent until the VIN, make and model are there', async () => {
  await open(() => ({}));
  expect(await screen.findByRole('button', { name: 'Add car' })).toBeDisabled();
  await fill();
  expect(screen.getByRole('button', { name: 'Add car' })).toBeEnabled();
});

it('sends the car and says when it is added', async () => {
  const { server, onAdded } = await open(() => reply(201, { vin: 'MA3FJEB1S00123456' }));
  await fill();
  await fireEvent.press(screen.getByRole('button', { name: 'Add car' }));
  await waitFor(() => expect(onAdded).toHaveBeenCalled());
  expect(server.calls.find((c) => c.path === '/api/me/cars')?.body).toMatchObject({
    vin: 'MA3FJEB1S00123456', make: 'Tata', model: 'Nexon', year: 2022, registration_no: null, odometer_km: 0,
  });
});

it('shows the server’s reason when the car cannot be added', async () => {
  const { onAdded } = await open(() => reply(409, { detail: 'this car is registered to another owner' }));
  await fill();
  await fireEvent.press(screen.getByRole('button', { name: 'Add car' }));
  expect(await screen.findByText(/another owner/)).toBeOnTheScreen();
  expect(onAdded).not.toHaveBeenCalled();
});
