/**
 * Account: who is signed in, their details and cars, whether notifications reach
 * this phone, signing out, and deleting the account.
 *
 * An owner's details come from /api/me (backend/app/api_me.py), which only ever
 * acts on the caller's own rows.
 */

import { useRouter } from 'expo-router';
import { useCallback, useEffect, useRef, useState } from 'react';
import { Switch, View } from 'react-native';

import AddCar from '@/components/AddCar';
import { Button, Card, Field, Meta, Notice, Screen, Txt } from '@/components/ui';
import { ApiError } from '@/lib/api';
import { useOptionalGarage } from '@/lib/garage';
import { usePushStatus } from '@/lib/push-status';
import { useInbox } from '@/screens/Inbox';
import { MyCarsSchema, ProfileSchema, type MyCar, type Profile } from '@/lib/schemas';
import { useSession } from '@/lib/session';
import { space, useTheme } from '@/theme';

const NOTIFICATIONS = {
  registered: 'Notifications are on. You hear about a problem before it strands you.',
  denied: 'Notifications are turned off in your phone’s settings. Turn them on there to hear about problems early.',
  unavailable: 'Notifications are not available in this build of the app.',
} as const;

/** Owners who signed up with their number have a placeholder email, never shown. */
const PHONE_ONLY_DOMAIN = '@phone.autosaarthi.invalid';
export const DELETE_PHRASE = 'delete my account';

const message = (e: unknown) => (e instanceof ApiError ? e.message : 'Something went wrong. Try again.');

export default function Account() {
  const { principal, signOut } = useSession();
  const push = usePushStatus();
  const [busy, setBusy] = useState(false);
  const owner = principal?.role === 'vehicle_owner';
  const email = typeof principal?.email === 'string' && !principal.email.endsWith(PHONE_ONLY_DOMAIN)
    ? principal.email : null;

  return (
    <Screen>
      <Txt step="display" weight="semibold" accessibilityRole="header">Account</Txt>
      <Card>
        <Meta>Signed in as</Meta>
        {typeof principal?.full_name === 'string' && <Txt step="title" weight="semibold" style={{ marginTop: space[2] }}>{principal.full_name}</Txt>}
        {email && <Txt tone="muted">{email}</Txt>}
      </Card>
      {owner && <OwnerDetails />}
      <Card>
        <Meta>Notifications</Meta>
        <Txt tone="secondary" style={{ marginTop: space[2] }}>{NOTIFICATIONS[push]}</Txt>
        {owner && <InboxLink />}
      </Card>
      <View style={{ gap: space[2] }}>
        <Button kind="ghost" busy={busy} onPress={async () => { setBusy(true); await signOut(); }}>Sign out</Button>
        <Txt step="bodySm" tone="muted">Signs you out on every device, and this phone stops getting alerts.</Txt>
      </View>
      {owner && <DeleteAccount />}
    </Screen>
  );
}

/** Every notification is also kept in the app; this opens them, saying how many are unread. */
function InboxLink() {
  const router = useRouter();
  const { box } = useInbox();
  const unread = box?.unread ?? 0;
  return (
    <View style={{ marginTop: space[3] }}>
      <Button kind="ghost" onPress={() => router.push('/inbox' as never)}>
        {unread ? `See notifications (${unread} unread)` : 'See notifications'}
      </Button>
    </View>
  );
}

function OwnerDetails() {
  const { api } = useSession();
  const [profile, setProfile] = useState<Profile | null>(null);
  const [cars, setCars] = useState<MyCar[] | null>(null);
  const [version, setVersion] = useState(0);
  const load = useCallback(() => setVersion((n) => n + 1), []);
  useEffect(() => {
    let live = true;
    Promise.all([api.get('/api/me/profile'), api.get('/api/me/cars')])
      .then(([p, c]) => {
        if (!live) return;
        setProfile(ProfileSchema.parse(p));
        setCars(MyCarsSchema.parse(c).cars);
      })
      // Offline or an older server: the rest of the screen still works.
      .catch(() => {});
    return () => { live = false; };
  }, [api, version]);

  if (!profile || !cars) return null;
  return (
    <>
      <ProfileCard profile={profile} onSaved={setProfile} />
      <CarsCard cars={cars} onChanged={load} />
    </>
  );
}

function ProfileCard({ profile, onSaved }: { profile: Profile; onSaved: (p: Profile) => void }) {
  const { api } = useSession();
  const { c } = useTheme();
  const [name, setName] = useState(profile.needs_name ? '' : profile.name);
  const [email, setEmail] = useState(profile.email ?? '');
  const [pushOk, setPushOk] = useState(profile.consent_push);
  const [callOk, setCallOk] = useState(profile.consent_voice);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<{ tone: 'alert' | 'info'; text: string } | null>(null);
  const inFlight = useRef(false);

  async function save() {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setNote(null);
    try {
      const next = ProfileSchema.parse(await api.patch('/api/me/profile', {
        name: name.trim(), email: email.trim(), consent_push: pushOk, consent_voice: callOk,
      }));
      onSaved(next);
      setNote({ tone: 'info', text: 'Saved.' });
    } catch (e) {
      setNote({ tone: 'alert', text: message(e) });
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  const toggle = (label: string, value: boolean, set: (v: boolean) => void) => (
    <View style={{ flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: space[3] }}>
      <Txt tone="secondary" style={{ flex: 1 }}>{label}</Txt>
      <Switch accessibilityLabel={label} value={value} onValueChange={set}
              trackColor={{ true: c.accentDeep, false: c.control }} />
    </View>
  );

  return (
    <Card>
      <View style={{ gap: space[3] }}>
        <Meta>Your details</Meta>
        <Field label="Name" value={name} onChangeText={setName} placeholder="What should we call you?"
               autoComplete="name" maxLength={80} />
        <Field label="Email (optional)" value={email} onChangeText={setEmail} keyboardType="email-address"
               autoCapitalize="none" autoComplete="email" />
        {profile.phone && <Txt step="bodySm" tone="muted">{`Mobile ${profile.phone}. You sign in with it, so it cannot be changed here.`}</Txt>}
        {toggle('Send me notifications about my car and bookings', pushOk, setPushOk)}
        {toggle('My service centre may call me', callOk, setCallOk)}
        {note && <Notice tone={note.tone}>{note.text}</Notice>}
        <Button kind="ghost" busy={busy} disabled={!name.trim()} onPress={save}>Save details</Button>
      </View>
    </Card>
  );
}

function CarsCard({ cars, onChanged }: { cars: MyCar[]; onChanged: () => void }) {
  const { api } = useSession();
  const garage = useOptionalGarage();
  const [adding, setAdding] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const changed = () => { onChanged(); garage?.reload(); };

  async function remove(vin: string) {
    setProblem(null);
    try {
      await api.del(`/api/me/cars/${encodeURIComponent(vin)}`);
      changed();
    } catch (e) {
      setProblem(message(e));
    }
  }

  return (
    <Card>
      <View style={{ gap: space[3] }}>
        <Meta>Your cars</Meta>
        {cars.length === 0 && <Txt tone="muted">No cars yet.</Txt>}
        {cars.map((car) => (
          <View key={car.vin} style={{ gap: space[1] }}>
            <Txt weight="semibold">{[car.make, car.model, car.variant].filter(Boolean).join(' ')}</Txt>
            <Txt step="bodySm" tone="muted" mono>{[car.registration_no, car.vin].filter(Boolean).join(' · ')}</Txt>
            {car.added_by_you
              ? <Button kind="ghost" onPress={() => remove(car.vin)}>{`Remove ${car.model}`}</Button>
              : <Txt step="bodySm" tone="muted">Registered by your service centre.</Txt>}
          </View>
        ))}
        {problem && <Notice>{problem}</Notice>}
        {adding
          ? <AddCar onAdded={() => { setAdding(false); changed(); }} onCancel={() => setAdding(false)} />
          : <Button kind="ghost" onPress={() => setAdding(true)}>Add a car</Button>}
      </View>
    </Card>
  );
}

function DeleteAccount() {
  const { api, signOut } = useSession();
  const [open, setOpen] = useState(false);
  const [phrase, setPhrase] = useState('');
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  async function remove() {
    setBusy(true);
    setProblem(null);
    try {
      await api.post('/api/me/delete', { confirm: phrase });
      await signOut();
    } catch (e) {
      setProblem(message(e));
      setBusy(false);
    }
  }

  return (
    <Card>
      <View style={{ gap: space[3] }}>
        <Meta>Delete your account</Meta>
        <Txt step="bodySm" tone="muted">
          Removes your account, the cars you added and their history. Your service centre keeps its own
          records of work on your car, no longer linked to you. This cannot be undone.
        </Txt>
        {open ? (
          <>
            <Field label={`Type “${DELETE_PHRASE}” to confirm`} value={phrase} onChangeText={setPhrase}
                   autoCapitalize="none" autoCorrect={false} />
            {problem && <Notice>{problem}</Notice>}
            <Button busy={busy} disabled={phrase.trim().toLowerCase() !== DELETE_PHRASE} onPress={remove}>
              Delete my account
            </Button>
            <Button kind="ghost" onPress={() => { setOpen(false); setPhrase(''); }}>Cancel</Button>
          </>
        ) : (
          <Button kind="ghost" onPress={() => setOpen(true)}>Delete account</Button>
        )}
      </View>
    </Card>
  );
}
