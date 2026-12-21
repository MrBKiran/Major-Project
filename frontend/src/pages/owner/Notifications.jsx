/**
 * The owner's notifications: what they were told about their car and their
 * bookings (backend/app/notifications.py). The same messages reach the phone as
 * pushes; here they can be read on the web, or on a phone with pushes turned off.
 */
import { useCallback, useEffect, useState } from "react";
import { api } from "../../api.js";
import { Badge, Card } from "../../ui.jsx";
import { ghostCls } from "../login/parts.jsx";

const TONE = { risk: "danger", booking_cancelled: "warn", reminder: "accent" };
const KIND_LABEL = {
  risk: "Car health", booking_confirmed: "Booking", booking_moved: "Booking",
  booking_cancelled: "Booking", reminder: "Reminder", message: "Message",
};

export function when(iso, now = new Date()) {
  const t = new Date(iso);
  const mins = Math.round((now - t) / 60000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins} min ago`;
  const hours = Math.round(mins / 60);
  if (hours < 24) return `${hours} h ago`;
  return t.toLocaleDateString("en-IN", { day: "numeric", month: "short" });
}

/** The inbox, and a way to refresh it after marking. */
export function useNotifications() {
  const [box, setBox] = useState(null);
  const [error, setError] = useState(null);
  const [version, setVersion] = useState(0);
  const reload = useCallback(() => setVersion((v) => v + 1), []);
  useEffect(() => {
    let live = true;
    api.get("/api/me/notifications")
      .then((b) => { if (live) { setBox(b); setError(null); } })
      .catch((e) => { if (live) setError(e.message || "Notifications could not be loaded."); });
    return () => { live = false; };
  }, [version]);
  return { box, error, reload };
}

export default function NotificationsCard({ onOpen }) {
  const { box, error, reload } = useNotifications();
  const [busy, setBusy] = useState(false);

  async function markAll() {
    setBusy(true);
    try {
      await api.post("/api/me/notifications/read", {});
      reload();
    } finally {
      setBusy(false);
    }
  }

  async function open(n) {
    if (!n.read) {
      await api.post("/api/me/notifications/read", { ids: [n.id] }).catch(() => {});
      reload();
    }
    onOpen?.(n);
  }

  const unread = box?.unread || 0;
  return (
    <Card
      title="Notifications"
      subtitle={unread ? `${unread} unread` : undefined}
      right={unread ? (
        <button type="button" onClick={markAll} disabled={busy} className={ghostCls}>
          Mark all read
        </button>
      ) : null}
    >
      {error ? (
        <p role="alert" className="px-5 py-4 text-body-sm text-p1-ink">{error}</p>
      ) : !box ? (
        <p className="px-5 py-4 text-body-sm text-fg-muted">Loading…</p>
      ) : box.notifications.length === 0 ? (
        <p className="px-5 py-4 text-body-sm text-fg-muted">
          Nothing yet. You'll hear here when a part needs attention, and about your bookings.
        </p>
      ) : (
        <ul aria-label="Notifications" className="divide-y divide-border">
          {box.notifications.map((n) => (
            <li key={n.id}>
              <button
                type="button"
                onClick={() => open(n)}
                aria-label={`${n.read ? "" : "Unread: "}${n.title}`}
                className="flex w-full items-start gap-3 px-5 py-3 text-left transition-colors hover:bg-surface-inset"
              >
                <span
                  aria-hidden
                  className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${n.read ? "bg-transparent" : "bg-accent"}`}
                />
                <span className="min-w-0 flex-1">
                  <span className="flex flex-wrap items-center gap-2">
                    <span className={`text-body ${n.read ? "text-fg-secondary" : "font-semibold text-fg-strong"}`}>
                      {n.title}
                    </span>
                    <Badge tone={TONE[n.kind] || "slate"}>{KIND_LABEL[n.kind] || "Message"}</Badge>
                  </span>
                  <span className="mt-0.5 block text-body-sm text-fg-muted">{n.body}</span>
                </span>
                <span className="shrink-0 text-caption text-fg-subtle">{when(n.created_at)}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
