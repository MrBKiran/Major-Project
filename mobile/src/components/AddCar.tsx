/** The form an owner fills in to add a car to their account (POST /api/me/cars). */

import { useRef, useState } from 'react';
import { View } from 'react-native';

import { ApiError } from '@/lib/api';
import { useSession } from '@/lib/session';
import { space } from '@/theme';

import { Button, Field, Notice, Txt } from './ui';

const EMPTY = { vin: '', registration_no: '', make: '', model: '', year: '', odometer_km: '' };

export default function AddCar({ onAdded, onCancel }: { onAdded: () => void; onCancel?: () => void }) {
  const { api } = useSession();
  const [car, setCar] = useState(EMPTY);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const inFlight = useRef(false);
  const set = (k: keyof typeof EMPTY) => (v: string) => setCar((c) => ({ ...c, [k]: v }));

  async function add() {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setProblem(null);
    try {
      await api.post('/api/me/cars', {
        vin: car.vin.trim(),
        registration_no: car.registration_no.trim() || null,
        make: car.make.trim(),
        model: car.model.trim(),
        year: car.year ? Number(car.year) : null,
        odometer_km: car.odometer_km ? Number(car.odometer_km) : 0,
      });
      setCar(EMPTY);
      onAdded();
    } catch (e) {
      setProblem(e instanceof ApiError ? e.message : 'Something went wrong. Try again.');
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  const ready = car.vin.trim().length === 17 && car.make.trim() && car.model.trim();
  return (
    <View style={{ gap: space[3] }}>
      <Field label="VIN" value={car.vin} onChangeText={set('vin')} autoCapitalize="characters" maxLength={17}
             autoCorrect={false} />
      <Txt step="bodySm" tone="muted">17 characters, printed on your registration certificate (RC).</Txt>
      <Field label="Registration number" value={car.registration_no} onChangeText={set('registration_no')}
             autoCapitalize="characters" placeholder="MH12AB1234" maxLength={16} />
      <Field label="Make" value={car.make} onChangeText={set('make')} placeholder="Maruti Suzuki" maxLength={32} />
      <Field label="Model" value={car.model} onChangeText={set('model')} placeholder="Swift" maxLength={64} />
      <Field label="Year" value={car.year} onChangeText={set('year')} keyboardType="number-pad" maxLength={4} />
      <Field label="Odometer (km)" value={car.odometer_km} onChangeText={set('odometer_km')} keyboardType="number-pad"
             maxLength={7} />
      {problem && <Notice>{problem}</Notice>}
      <Button onPress={add} busy={busy} disabled={!ready}>Add car</Button>
      {onCancel && <Button kind="ghost" onPress={onCancel}>Cancel</Button>}
    </View>
  );
}
