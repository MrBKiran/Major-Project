/**
 * Notifications: what the owner was told about their car and their bookings
 * (backend/app/notifications.py). Every push is also kept here, so one missed
 * on the lock screen, or never shown because notifications are off, can still
 * be read. Tapping one opens what it is about, as tapping the push does.
 */

import { useRouter } from 'expo-router';
import { useCallback, useEffect, useState } from 'react';
import { Pressable, View } from 'react-native';

import { Button, Card, Meta, Notice, Screen, Skeleton, Txt } from '@/components/ui';
import { routeForNotification } from '@/lib/push';
import { InboxSchema, type Inbox as InboxData, type InboxItem } from '@/lib/schemas';
import { useSession } from '@/lib/session';
import { space, useTheme } from '@/theme';

const KIND_LABEL: Record<string, string> = {
  risk: 'Car health', booking_confirmed: 'Booking', booking_moved: 'Booking',
  booking_cancelled: 'Booking', reminder: 'Reminder',
};

export function ago(iso: string, now: Date = new Date()): string {
  const mins = Math.round((now.getTime() - new Date(iso).getTime()) / 60000);
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins} min ago`;
  const hours = Math.round(mins / 60);
  if (hours < 24) return `${hours} h ago`;
  return new Date(iso).toLocaleDateString('en-IN', { day: 'numeric', month: 'short' });
}

/** The inbox, reloaded on demand. `null` until it first arrives. */
export function useInbox() {
  const { api } = useSession();
  const [box, setBox] = useState<InboxData | null>(null);
  const [failed, setFailed] = useState(false);
  const [version, setVersion] = useState(0);
  const reload = useCallback(() => setVersion((n) => n + 1), []);
  useEffect(() => {
    let live = true;
    api.get('/api/me/notifications')
      .then((b) => { if (live) { setBox(InboxSchema.parse(b)); setFailed(false); } })
      .catch(() => { if (live) setFailed(true); });
    return () => { live = false; };
  }, [api, version]);
  return { box, failed, reload };
}

export default function Inbox() {
  const { api } = useSession();
  const router = useRouter();
  const { box, failed, reload } = useInbox();
  const [busy, setBusy] = useState(false);

  async function open(n: InboxItem) {
    if (!n.read) await api.post('/api/me/notifications/read', { ids: [n.id] }).catch(() => {});
    reload();
    const route = routeForNotification({ deeplink: n.deeplink });
    if (route !== '/') router.push(route as never);
  }

  async function markAll() {
    setBusy(true);
    try {
      await api.post('/api/me/notifications/read', {});
      reload();
    } finally {
      setBusy(false);
    }
  }

  if (failed && !box) {
    return (
      <Screen>
        <Notice>Notifications could not be loaded. Check your connection.</Notice>
        <Button kind="ghost" onPress={reload}>Try again</Button>
      </Screen>
    );
  }
  if (!box) return <Screen><Skeleton label="Loading notifications" blocks={[{ height: 72 }, { height: 72 }]} /></Screen>;

  return (
    <Screen>
      {box.notifications.length === 0 ? (
        <Card>
          <Txt tone="muted">Nothing yet. You will hear here when a part needs attention, and about your bookings.</Txt>
        </Card>
      ) : (
        <>
          {box.unread > 0 && (
            <View style={{ flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center' }}>
              <Txt step="bodySm" tone="muted">{`${box.unread} unread`}</Txt>
              <Button kind="ghost" busy={busy} onPress={markAll}>Mark all read</Button>
            </View>
          )}
          {box.notifications.map((n) => <Row key={n.id} n={n} onPress={() => open(n)} />)}
        </>
      )}
    </Screen>
  );
}

function Row({ n, onPress }: { n: InboxItem; onPress: () => void }) {
  const { c } = useTheme();
  return (
    <Pressable onPress={onPress} accessibilityRole="button"
               accessibilityLabel={`${n.read ? '' : 'Unread: '}${n.title}. ${n.body}`}>
      <Card>
        <View style={{ flexDirection: 'row', gap: space[3], alignItems: 'flex-start' }}>
          <View style={{ width: 8, height: 8, borderRadius: 4, marginTop: 7,
                         backgroundColor: n.read ? 'transparent' : c.accentDeep }} />
          <View style={{ flex: 1, gap: space[1] }}>
            <Meta>{KIND_LABEL[n.kind] ?? 'Message'}</Meta>
            <Txt step="lead" weight={n.read ? 'regular' : 'semibold'}>{n.title}</Txt>
            <Txt step="bodySm" tone="muted">{n.body}</Txt>
          </View>
          <Txt step="caption" tone="subtle">{ago(n.created_at)}</Txt>
        </View>
      </Card>
    </Pressable>
  );
}
