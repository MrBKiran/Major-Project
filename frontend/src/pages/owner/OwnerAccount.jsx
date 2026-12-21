/**
 * The owner's own account: who they are, the cars in their garage, and deleting it.
 *
 * Backed by /api/me (backend/app/api_me.py), which only ever acts on the caller's
 * own rows. Used in two places: the Account page, for a signed-in owner, and the
 * owner app's first run, when a new owner has no car yet (`Onboarding`).
 */

import { useCallback, useEffect, useState } from "react";
import { api } from "../../api.js";
import { useAuth } from "../../auth/AuthContext.jsx";
import { Badge, Card } from "../../ui.jsx";
import { ErrorNote, Field, InfoNote, ghostCls, inputCls, submitCls } from "../login/parts.jsx";

export const DELETE_PHRASE = "delete my account";

const LANGUAGES = [
  ["english", "English"],
  ["hindi", "Hindi"],
  ["hinglish", "Hinglish"],
];

function useCentres() {
  const [centres, setCentres] = useState([]);
  useEffect(() => {
    api.get("/api/centers").then((d) => setCentres(d.centers || [])).catch(() => setCentres([]));
  }, []);
  return centres;
}

/** Profile, cars and deletion, for the Account page. */
export default function OwnerAccount() {
  const [profile, setProfile] = useState(null);
  const [error, setError] = useState(null);
  const load = useCallback(
    () => api.get("/api/me/profile").then(setProfile).catch((e) => setError(e.message)),
    [],
  );
  useEffect(() => { load(); }, [load]);

  if (!profile) {
    return <Card title="Your details"><p className="px-5 py-4 text-body-sm text-fg-muted">{error || "Loading…"}</p></Card>;
  }
  return (
    <>
      <ProfileCard profile={profile} onSaved={setProfile} />
      <CarsCard />
      <DeleteAccountCard />
    </>
  );
}

export function ProfileCard({ profile, onSaved }) {
  const centres = useCentres();
  const [form, setForm] = useState(() => ({
    name: profile.needs_name ? "" : profile.name,
    email: profile.email || "",
    language: profile.language,
    preferred_centre_id: profile.preferred_centre?.id || "",
    consent_push: profile.consent_push,
    consent_voice: profile.consent_voice,
  }));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [saved, setSaved] = useState(false);
  const set = (k) => (e) => {
    const v = e.target.type === "checkbox" ? e.target.checked : e.target.value;
    setForm((f) => ({ ...f, [k]: v }));
    setSaved(false);
  };

  async function submit(e) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const next = await api.patch("/api/me/profile", {
        ...form,
        name: form.name.trim(),
        preferred_centre_id: form.preferred_centre_id || null,
      });
      onSaved?.(next);
      setSaved(true);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title="Your details" subtitle="How we address you, and how we may reach you.">
      <form onSubmit={submit} className="space-y-4 px-5 py-4">
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Name">
            <input required maxLength={80} autoComplete="name" value={form.name} onChange={set("name")}
              className={inputCls} placeholder="What should we call you?" />
          </Field>
          <Field label="Email" hint="Optional. For receipts and reminders.">
            <input type="email" autoComplete="email" value={form.email} onChange={set("email")} className={inputCls} />
          </Field>
          <Field label="Mobile number" hint="You sign in with it, so it cannot be changed here.">
            <input readOnly value={profile.phone || "Not set"} className={`${inputCls} opacity-70`} />
          </Field>
          <Field label="Language">
            <select value={form.language} onChange={set("language")} className={inputCls}>
              {LANGUAGES.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
            </select>
          </Field>
          <Field label="Preferred service centre">
            <select value={form.preferred_centre_id} onChange={set("preferred_centre_id")} className={inputCls}>
              <option value="">No preference</option>
              {centres.map((c) => <option key={c.id} value={c.id}>{c.name} · {c.city}</option>)}
            </select>
          </Field>
        </div>
        <fieldset className="space-y-2">
          <legend className="mb-1.5 text-label font-medium text-fg-muted">Contact</legend>
          <label className="flex items-center gap-2 text-body-sm text-fg-secondary">
            <input type="checkbox" checked={form.consent_push} onChange={set("consent_push")} />
            Send me notifications about my car and bookings
          </label>
          <label className="flex items-center gap-2 text-body-sm text-fg-secondary">
            <input type="checkbox" checked={form.consent_voice} onChange={set("consent_voice")} />
            My service centre may call me
          </label>
        </fieldset>
        <ErrorNote>{error}</ErrorNote>
        {saved && <InfoNote>Saved.</InfoNote>}
        <button type="submit" disabled={busy} className={`${submitCls} sm:w-auto sm:px-6`}>
          {busy ? "Saving…" : "Save"}
        </button>
      </form>
    </Card>
  );
}

const EMPTY_CAR = { vin: "", registration_no: "", make: "", model: "", variant: "", year: "", odometer_km: "", city: "" };

/** The form a new owner fills in to add a car. */
export function AddCarForm({ onAdded, onCancel }) {
  const [car, setCar] = useState(EMPTY_CAR);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const set = (k) => (e) => setCar((c) => ({ ...c, [k]: e.target.value }));

  async function submit(e) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const added = await api.post("/api/me/cars", {
        ...car,
        vin: car.vin.trim(),
        registration_no: car.registration_no.trim() || null,
        year: car.year ? Number(car.year) : null,
        odometer_km: car.odometer_km ? Number(car.odometer_km) : 0,
      });
      setCar(EMPTY_CAR);
      onAdded?.(added);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="space-y-4" aria-label="Add a car">
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="VIN" hint="17 characters, on your registration certificate (RC).">
          <input required minLength={17} maxLength={17} value={car.vin} onChange={set("vin")}
            className={`${inputCls} font-mono`} autoCapitalize="characters" spellCheck={false} />
        </Field>
        <Field label="Registration number" hint="As on the number plate, e.g. MH12AB1234.">
          <input maxLength={16} value={car.registration_no} onChange={set("registration_no")}
            className={inputCls} autoCapitalize="characters" />
        </Field>
        <Field label="Make">
          <input required maxLength={32} value={car.make} onChange={set("make")} className={inputCls}
            placeholder="e.g. Maruti Suzuki" />
        </Field>
        <Field label="Model">
          <input required maxLength={64} value={car.model} onChange={set("model")} className={inputCls}
            placeholder="e.g. Swift" />
        </Field>
        <Field label="Variant">
          <input maxLength={64} value={car.variant} onChange={set("variant")} className={inputCls} />
        </Field>
        <Field label="Year">
          <input type="number" min={1980} max={new Date().getFullYear() + 1} value={car.year}
            onChange={set("year")} className={inputCls} />
        </Field>
        <Field label="Odometer (km)">
          <input type="number" min={0} max={2000000} value={car.odometer_km} onChange={set("odometer_km")}
            className={inputCls} />
        </Field>
        <Field label="City">
          <input maxLength={64} value={car.city} onChange={set("city")} className={inputCls} />
        </Field>
      </div>
      <ErrorNote>{error}</ErrorNote>
      <div className="flex gap-2">
        <button type="submit" disabled={busy} className={`${submitCls} sm:w-auto sm:px-6`}>
          {busy ? "Adding…" : "Add car"}
        </button>
        {onCancel && <button type="button" className={ghostCls} onClick={onCancel}>Cancel</button>}
      </div>
    </form>
  );
}

export function CarsCard() {
  const [cars, setCars] = useState(null);
  const [adding, setAdding] = useState(false);
  const [error, setError] = useState(null);
  const load = useCallback(
    () => api.get("/api/me/cars").then((d) => setCars(d.cars)).catch((e) => setError(e.message)),
    [],
  );
  useEffect(() => { load(); }, [load]);

  async function remove(vin) {
    if (!window.confirm("Remove this car and its history from your account?")) return;
    setError(null);
    try {
      await api.del(`/api/me/cars/${encodeURIComponent(vin)}`);
      load();
    } catch (err) {
      setError(err.message);
    }
  }

  return (
    <Card title="Your cars" subtitle="Cars you added, and any your service centre registered to you.">
      <div className="space-y-4 px-5 py-4">
        {cars === null ? (
          <p className="text-body-sm text-fg-muted">{error || "Loading…"}</p>
        ) : cars.length === 0 && !adding ? (
          <p className="text-body-sm text-fg-tertiary">No cars yet.</p>
        ) : (
          <ul className="divide-y divide-border">
            {cars.map((c) => (
              <li key={c.vin} className="flex items-center justify-between gap-3 py-2">
                <div className="min-w-0">
                  <p className="text-body font-medium text-fg-strong">
                    {[c.make, c.model, c.variant].filter(Boolean).join(" ")}
                  </p>
                  <p className="truncate font-mono text-label text-fg-muted">
                    {[c.registration_no, c.vin].filter(Boolean).join(" · ")}
                  </p>
                </div>
                {c.added_by_you ? (
                  <button type="button" className={ghostCls} onClick={() => remove(c.vin)}>Remove</button>
                ) : (
                  <Badge tone="slate">from your service centre</Badge>
                )}
              </li>
            ))}
          </ul>
        )}
        {adding ? (
          <AddCarForm onAdded={() => { setAdding(false); load(); }} onCancel={() => setAdding(false)} />
        ) : (
          <button type="button" className={ghostCls} onClick={() => setAdding(true)}>Add a car</button>
        )}
        {!adding && <ErrorNote>{error}</ErrorNote>}
      </div>
    </Card>
  );
}

export function DeleteAccountCard() {
  const { logout } = useAuth();
  const [open, setOpen] = useState(false);
  const [phrase, setPhrase] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  async function submit(e) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.post("/api/me/delete", { confirm: phrase });
      await logout();
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
  }

  return (
    <Card title="Delete your account" subtitle="Removes your account, the cars you added and their history.">
      <div className="space-y-3 px-5 py-4">
        <p className="text-body-sm text-fg-tertiary">
          Records your service centre keeps about work on your car stay with them, but are no longer
          linked to you, and they will not call or notify you. This cannot be undone.
        </p>
        {open ? (
          <form onSubmit={submit} className="space-y-3">
            <Field label={`Type "${DELETE_PHRASE}" to confirm`}>
              <input autoFocus value={phrase} onChange={(e) => setPhrase(e.target.value)} className={inputCls}
                autoComplete="off" />
            </Field>
            <ErrorNote>{error}</ErrorNote>
            <div className="flex gap-2">
              <button type="submit" disabled={busy || phrase.trim().toLowerCase() !== DELETE_PHRASE}
                className="rounded-lg bg-p1 px-4 py-2.5 text-body font-semibold text-white transition hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-50">
                {busy ? "Deleting…" : "Delete my account"}
              </button>
              <button type="button" className={ghostCls} onClick={() => { setOpen(false); setPhrase(""); }}>
                Cancel
              </button>
            </div>
          </form>
        ) : (
          <button type="button" className={ghostCls} onClick={() => setOpen(true)}>Delete account…</button>
        )}
      </div>
    </Card>
  );
}

/** A new owner's first run: their name if we do not have it, then their first car. */
export function Onboarding({ onDone }) {
  const [profile, setProfile] = useState(null);
  const [name, setName] = useState("");
  const [error, setError] = useState(null);
  useEffect(() => {
    api.get("/api/me/profile").then(setProfile).catch((e) => setError(e.message));
  }, []);

  async function addAndFinish() {
    try {
      if (profile?.needs_name && name.trim()) await api.patch("/api/me/profile", { name: name.trim() });
    } catch {
      // The car is what matters here; the name can be set later on the Account page.
    }
    onDone?.();
  }

  return (
    <div className="space-y-5 p-6">
      <div>
        <h2 className="text-title font-semibold text-fg-strong">Welcome to AutoSaarthi</h2>
        <p className="mt-1 text-body-sm text-fg-tertiary">
          Add your car to see its health, get warned before a part fails, and book a service.
        </p>
      </div>
      <ErrorNote>{error}</ErrorNote>
      {profile?.needs_name && (
        <Field label="Your name">
          <input maxLength={80} autoComplete="name" value={name} onChange={(e) => setName(e.target.value)}
            className={inputCls} placeholder="What should we call you?" />
        </Field>
      )}
      <AddCarForm onAdded={addAndFinish} />
    </div>
  );
}
