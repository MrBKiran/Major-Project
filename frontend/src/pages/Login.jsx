/**
 * Sign in.
 *
 * Three ways in — email + password, Google, phone number + code — that all end in the same
 * place on the backend, and so share the same follow-on steps here:
 *
 *   choose   the account holds more than one role (ops@ramanlogistics.example is a fleet
 *            manager AND a personal vehicle owner) and the server returns the list instead
 *            of picking one. The user has already authenticated by then; only which hat
 *            they are wearing is open.
 *   mfa      a second factor is owed: the 6-digit code from an authenticator app, or a
 *            recovery code.
 *   enroll   the role REQUIRES a second factor that is not set up yet. The server has
 *            issued an enrolment-only session; the user sets one up, and finishing that
 *            signs them in.
 *
 * Which methods are offered comes from GET /api/auth/config, so a button never appears for
 * something the deployment cannot do.
 */

import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { api } from "../api.js";
import { useAuth } from "../auth/AuthContext.jsx";
import GoogleButton from "../auth/GoogleButton.jsx";
import EnrollFlow from "./login/EnrollFlow.jsx";
import MfaStep from "./login/MfaStep.jsx";
import PhoneSignIn from "./login/PhoneSignIn.jsx";
import { BrandMark } from "../ui.jsx";
import { BlurText, DotGrid, FlipText, gsap, Magnetic, Marquee, reducedMotion, Scene, SignalChip, Tilt } from "../fx";
import { navigate } from "../route.js";
import { ThemeToggle, useThemeMode } from "../theme.jsx";
import { ErrorNote, Field, inputCls, submitCls } from "./login/parts.jsx";

const METHOD_LABELS = { password: "Email", phone_otp: "Phone" };

const SUBTITLES = {
  console: "Agentic predictive maintenance — OEM console",
  owner: "Your car's health, and when it needs service",
};

export default function Login({ defaultMethod = "password", surface = "console" }) {
  const auth = useAuth();
  const [config, setConfig] = useState(null);
  const [method, setMethod] = useState(defaultMethod);
  const [stage, setStage] = useState({ name: "credentials" });
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  // The card swings up out of the page in perspective once, on arrival. GSAP's
  // clearProps removes its inline transform afterwards so the Tilt wrapper's own
  // transform is the only one left.
  const cardRef = useRef(null);
  useLayoutEffect(() => {
    if (!cardRef.current || reducedMotion()) return undefined;
    const tween = gsap.from(cardRef.current, {
      opacity: 0, y: 60, rotationX: -22, transformPerspective: 1000, transformOrigin: "50% 100%",
      duration: 1.15, delay: 0.3, ease: "expo.out",
      clearProps: "opacity,transform,transformPerspective,transformOrigin",
    });
    return () => tween.kill();
  }, []);

  useEffect(() => {
    api
      .get("/api/auth/config")
      .then(setConfig)
      .catch(() => setConfig({ methods: ["password"], google_client_id: null }));
  }, []);

  const methods = config?.methods ?? ["password"];
  const tabs = methods.filter((m) => m !== "google");
  // A default that this deployment does not offer falls back to the first one it does.
  const active = tabs.includes(method) ? method : tabs[0];

  /**
   * Run a sign-in call and route its outcome. `again(membership)` is how the same
   * credential is presented once the user has picked a role.
   */
  async function run(call, again) {
    setBusy(true);
    setError(null);
    const res = await call();
    setBusy(false);
    if (res.ok) return; // AuthContext has moved the app on to the console
    if (res.needsChoice) return setStage({ name: "choose", memberships: res.memberships, again });
    if (res.mfa) return setStage({ name: "mfa", token: res.mfa.token });
    if (res.enroll) return setStage({ name: "enroll" });
    setError(res.error || "Sign-in failed");
  }

  const submitPassword = (e) => {
    e.preventDefault();
    run(
      () => auth.login(email, password),
      (m) => auth.login(email, password, m.org_id, m.role),
    );
  };

  const submitGoogle = (credential) =>
    run(
      () => auth.loginWithGoogle(credential),
      (m) => auth.loginWithGoogle(credential, m.org_id, m.role),
    );

  const submitPhone = (phone, code) =>
    run(
      () => auth.verifyPhoneCode(phone, code),
      (m) => auth.verifyPhoneCode(phone, code, m.org_id, m.role),
    );

  const reset = () => {
    setStage({ name: "credentials" });
    setError(null);
  };

  // Staff get the full welcome — the road, the headline, the ticker. The owner's
  // phone sign-in stays a single compact column: it is a utility screen on a small
  // display, and the hero would only push the form below the fold.
  const showHero = surface === "console";

  return (
    <div className={`relative flex min-h-full overflow-hidden ${showHero ? "lg:grid lg:grid-cols-[1.12fr_1fr]" : ""}`}>
      {showHero && <Hero />}

      <div className="relative flex flex-1 items-center justify-center px-4 py-10">
        <div aria-hidden className="aurora aurora-rich"><i /><i /><i /><i /><i /></div>
        {/* Signed out, the theme can still be chosen. */}
        <div className="absolute right-4 top-4 z-[1]"><ThemeToggle compact /></div>
        {/* The console's sign-in is reached from the public site; the owner's phone app has no site to go back to. */}
        {showHero && (
          <button
            type="button"
            onClick={() => navigate("/")}
            className="absolute left-4 top-4 z-[1] rounded-md px-2 py-1 text-label text-fg-muted transition hover:text-fg-strong"
          >
            ← Back to site
          </button>
        )}

      <div className="animate-in relative w-full max-w-sm">
        <div className="mb-8 text-center">
          <BrandMark className="mx-auto mb-3 h-11 w-11 rounded-xl" />
          <h1 className="text-title-sm font-semibold text-fg-strong">AutoSaarthi</h1>
          <p className="mt-1 text-body-sm text-fg-muted">{SUBTITLES[surface]}</p>
        </div>

        <div ref={cardRef}>
        <Tilt max={4} className="rounded-xl">
        <div className="beam rounded-xl border border-border bg-surface-card/90 p-6 shadow-[0_18px_50px_-28px_rgba(0,0,0,0.25)] backdrop-blur">
          {stage.name === "credentials" && (
            <div className="space-y-4">
              {tabs.length > 1 && (
                <div role="tablist" className="grid grid-flow-col gap-1 rounded-lg bg-surface-page p-1">
                  {tabs.map((m) => (
                    <button
                      key={m}
                      role="tab"
                      aria-selected={active === m}
                      onClick={() => { setMethod(m); setError(null); }}
                      className={`rounded-md px-3 py-1.5 text-label font-medium transition ${
                        active === m ? "bg-surface-inset text-fg-strong" : "text-fg-muted hover:text-fg-secondary"
                      }`}
                    >
                      {METHOD_LABELS[m] ?? m}
                    </button>
                  ))}
                </div>
              )}

              {active === "phone_otp" ? (
                <PhoneSignIn busy={busy} error={error} onVerify={submitPhone} signup={Boolean(config?.owner_signup)} />
              ) : (
                <form onSubmit={submitPassword} className="space-y-4">
                  <Field label="Email">
                    <input
                      type="email"
                      required
                      autoFocus
                      autoComplete="username"
                      value={email}
                      onChange={(e) => setEmail(e.target.value)}
                      className={inputCls}
                      placeholder="you@example.com"
                    />
                  </Field>
                  <Field label="Password">
                    <input
                      type="password"
                      required
                      autoComplete="current-password"
                      value={password}
                      onChange={(e) => setPassword(e.target.value)}
                      className={inputCls}
                      placeholder="••••••••"
                    />
                  </Field>
                  <ErrorNote>{error}</ErrorNote>
                  <Magnetic strength={0.12}>
                    <button type="submit" disabled={busy} className={submitCls}>
                      {busy ? "Signing in…" : "Sign in"}
                    </button>
                  </Magnetic>
                </form>
              )}

              {methods.includes("google") && config?.google_client_id && (
                <>
                  <div className="flex items-center gap-3 text-label text-fg-subtle">
                    <span className="h-px flex-1 bg-border" />
                    or
                    <span className="h-px flex-1 bg-border" />
                  </div>
                  <GoogleButton
                    clientId={config.google_client_id}
                    onCredential={submitGoogle}
                    onError={setError}
                  />
                </>
              )}
            </div>
          )}

          {stage.name === "choose" && (
            <div className="animate-in space-y-3">
              <p className="text-body-sm text-fg-tertiary">This account holds more than one role. Continue as:</p>
              {stage.memberships.map((m, i) => (
                <button
                  key={`${m.org_id}:${m.role}`}
                  disabled={busy}
                  onClick={() => run(() => stage.again(m), stage.again)}
                  style={{ animationDelay: `${i * 50}ms` }}
                  className="animate-in w-full rounded-lg border border-border bg-surface-inset/60 px-4 py-3 text-left transition duration-150 hover:-translate-y-0.5 hover:border-accent/50 hover:bg-surface-inset active:translate-y-0 disabled:opacity-50"
                >
                  <div className="text-body-sm font-medium text-fg-strong">{m.org_name}</div>
                  <div className="mt-0.5 text-label text-fg-muted">
                    {m.role.replace(/_/g, " ")}
                  </div>
                </button>
              ))}
              <ErrorNote>{error}</ErrorNote>
              <button onClick={reset} className="text-label text-fg-muted hover:text-fg-secondary">
                ← back
              </button>
            </div>
          )}

          {stage.name === "mfa" && (
            <MfaStep
              busy={busy}
              error={error}
              onBack={reset}
              onSubmit={(code) => run(() => auth.verifyMfa(stage.token, code))}
            />
          )}

          {stage.name === "enroll" && (
            <div className="space-y-4">
              <p className="rounded-lg border border-accent/30 bg-accent/10 px-3 py-2 text-label text-fg-secondary">
                Your role requires two-step verification. Set it up to finish signing in.
              </p>
              <EnrollFlow
                onCancel={async () => { await auth.logout(); reset(); }}
                onDone={(session) => (session ? auth.completeSession(session) : reset())}
              />
            </div>
          )}
        </div>
        </Tilt>
        </div>

        {import.meta.env.DEV && (
          <p className="mt-5 text-center text-caption text-fg-subtle">
            Development build — every seeded account uses password{" "}
            <code className="rounded bg-surface-card px-1 py-0.5 font-mono text-fg-tertiary">autosaarthi</code>
          </p>
        )}
      </div>
      </div>
    </div>
  );
}

// What the platform is doing, as a ticker. Illustrative — it sits on the sign-in
// screen, before any data is loaded, so nothing here is a live reading.
const TICKER = [
  ["danger", "Water pump wear 82%"],
  ["gold", "Battery voltage sag · 11.8 V"],
  ["good", "Service slot held · Pune"],
  ["teal", "Owner call completed"],
  ["danger", "Brake pads 14% left"],
  ["info", "CAPA 2022-1096 matched"],
  ["gold", "Oil pressure dipping"],
  ["violet", "Prompt injection blocked"],
];
const TICKER_DOT = {
  danger: "bg-p1", warn: "bg-p2", good: "bg-ok", info: "bg-p3",
  teal: "bg-[var(--scene-teal)]", violet: "bg-[var(--scene-violet)]", gold: "bg-[var(--scene-gold)]",
};

/** The sign-in welcome for staff: the brand's road, coming at you. Decorative
 *  apart from the headline and the sentence under it. */
function Hero() {
  // The 3D world reads its colours once, so it is rebuilt when the theme changes.
  const { night } = useThemeMode();
  return (
    <section
      aria-label="What AutoSaarthi does"
      className="relative hidden overflow-hidden border-r border-border bg-surface-panel lg:flex lg:flex-col"
    >
      <DotGrid className="absolute inset-0 h-full w-full opacity-70" />
      <div aria-hidden className="aurora aurora-rich"><i /><i /><i /><i /><i /></div>
      {/* The whole hero is the 3D world; the headline sits in its sky. Where WebGL is
          missing it falls back to the SVG road along the bottom edge. */}
      <Scene key={night ? "night" : "day"} className="absolute inset-0" fallbackClassName="absolute inset-x-0 bottom-0 h-[66%]" />

      {/* A wash of the hero's own ground colour keeps the headline legible over the skyline. */}
      <div aria-hidden className="pointer-events-none absolute inset-x-0 top-0 h-[48%] bg-gradient-to-b from-surface-panel via-surface-panel/75 to-transparent" />

      <div className="relative z-[1] px-12 pt-16 xl:px-16">
        <FlipText text="Predict · Call · Book · Learn" className="text-label font-medium text-fg-secondary" />
        <BlurText
          as="p"
          className="splash mt-3 block max-w-[15ch] text-fg-strong"
          parts={["Fix it before it", { text: "breaks.", className: "splash-shift" }]}
        />
        <p className="mt-5 max-w-md text-lead text-fg-secondary">
          A Master Agent watches every vehicle&apos;s telemetry, calls the owner, books the slot
          and tells the plant what to fix.
        </p>
      </div>

      <SignalChip tone="danger" label="Water pump · wear 82%" value="Fails in ~9 days" className="left-[7%] top-[47%]" />
      <SignalChip tone="good" label="Slot booked · Pune" value="Tue 10:30" delay={0.4} className="right-[9%] top-[41%]" />
      <SignalChip tone="info" label="Plant feedback" value="CAPA draft ready" delay={0.8} className="right-[17%] top-[61%]" />
      <SignalChip tone="violet" label="Security guard" value="Injection blocked" delay={1.2} className="left-[14%] top-[66%]" />
      <SignalChip tone="teal" label="Owner call" value="Said yes · 38 s" delay={1.6} className="left-[40%] top-[53%]" />

      <div className="relative z-[1] mt-auto pb-7">
        <Marquee>
          {TICKER.map(([tone, text]) => (
            <span key={text} className="glass flex shrink-0 items-center gap-2 rounded-full px-3.5 py-1.5 text-label text-fg-secondary">
              <span className={`h-1.5 w-1.5 rounded-full ${TICKER_DOT[tone]}`} />
              {text}
            </span>
          ))}
        </Marquee>
      </div>
    </section>
  );
}
