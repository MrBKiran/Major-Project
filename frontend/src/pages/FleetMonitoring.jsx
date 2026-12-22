/**
 * Slide 1 — Fleet Monitoring.
 *
 * A scoped list (an OEM sees its brand, a dealer its centre's cars, an owner
 * their own vehicle — /api/fleet applies the row predicate server-side, this
 * page never filters client-side) with a drill-down into one vehicle's live
 * telemetry, standing predictions, and service history.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import {
  CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { api, ApiError } from "../api.js";
import { useAuth } from "../auth/AuthContext.jsx";
import { featureLabel, formatDate, pluralize } from "@autosaarthi/core";
import { Badge, Card, CHART, Dialog, Empty, SeverityPill, Skeleton, SkeletonStatRow, StatStrip } from "../ui.jsx";
import { TwinScene } from "../fx";
import { useThemeMode } from "../theme.jsx";
import { inputCls } from "./login/parts.jsx";

export default function FleetMonitoring() {
  const { can } = useAuth();
  const [fleet, setFleet] = useState(null);
  const [error, setError] = useState(null);
  const [selected, setSelected] = useState(null);
  const [query, setQuery] = useState("");
  const [band, setBand] = useState("all");

  useEffect(() => {
    api.get("/api/fleet", { limit: 100 })
      .then((d) => {
        setFleet(d);
        if (d.vehicles.length) setSelected(d.vehicles[0].vin);
      })
      .catch((e) => setError(e.message || String(e)));
  }, []);

  // A run changes the car's predictions, so its row, the counts and the failure
  // horizon are out of date. A failed reload keeps what is on screen.
  const refreshFleet = () => api.get("/api/fleet", { limit: 100 }).then(setFleet).catch(() => {});

  if (error) return <Empty icon="search">Could not load fleet — {error}</Empty>;
  if (!fleet) {
    return (
      <div className="space-y-5">
        <SkeletonStatRow />
        <Card title="Fleet">
          <div className="space-y-2.5">
            {Array.from({ length: 6 }).map((_, i) => (
              <Skeleton key={i} className="h-11 w-full" />
            ))}
          </div>
        </Card>
      </div>
    );
  }

  const { vehicles, page_counts, page, scope } = fleet;

  // Searching and the urgency chips only narrow what is shown of the list the
  // server already scoped to this person; nothing here widens it.
  const bandOf = (v) => (v.severity === "P1" ? "urgent" : v.severity ? "watch" : "healthy");
  const counts = {
    all: vehicles.length,
    urgent: vehicles.filter((v) => bandOf(v) === "urgent").length,
    watch: vehicles.filter((v) => bandOf(v) === "watch").length,
    healthy: vehicles.filter((v) => bandOf(v) === "healthy").length,
  };
  const needle = query.trim().toLowerCase();
  const shown = vehicles.filter((v) => (band === "all" || bandOf(v) === band)
    && (!needle || `${v.model} ${v.vin} ${v.city ?? ""} ${v.component ?? ""}`.toLowerCase().includes(needle)));

  if (!vehicles.length) {
    return (
      <Empty>
        No vehicles in scope for {scope.org} ({scope.kind}). Nothing to show —
        this is not an error, just an empty fleet.
      </Empty>
    );
  }

  return (
    <div className="space-y-5">
      <StatStrip items={[
        { value: page.total ?? vehicles.length, label: "Vehicles in scope", sub: scope.org },
        { value: page_counts.p1, label: "P1, urgent", tone: "danger" },
        { value: page_counts.at_risk - page_counts.p1, label: "P2–P3, to watch", tone: "warn" },
        { value: page_counts.healthy, label: "Healthy", tone: "good" },
      ]} />

      <FailureHorizon vehicles={vehicles} counts={counts} selected={selected} onSelect={setSelected} />

      <div className="grid gap-5 lg:grid-cols-[1.1fr_1.4fr]">
        <Card
          title="Fleet"
          subtitle={`Sorted by severity · ${scope.kind} scope`}
          className="overflow-hidden"
        >
          {/* A scroll box inside a scrolling page: focusable so the keyboard can
              scroll it, and counted below so a row cut by its edge reads as
              "more", not as a rendering fault. */}
          <div className="-mx-5 -mt-5 mb-3 space-y-2.5 border-b border-border px-5 py-3">
            <input
              type="search"
              aria-label="Search vehicles"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search model, VIN, city or part…"
              className={inputCls}
            />
            <div role="group" aria-label="Filter by urgency" className="flex flex-wrap gap-1.5">
              {Object.keys(BAND_LABEL).map((k) => (
                <button
                  key={k}
                  type="button"
                  aria-pressed={band === k}
                  onClick={() => setBand(k)}
                  className={`flex items-center gap-1.5 rounded-full border px-3 py-1 text-label font-medium transition-colors duration-200 ${
                    band === k
                      ? "border-accent/50 bg-accent/10 text-accent-ink"
                      : "border-border bg-surface-card text-fg-muted hover:border-fg-subtle hover:text-fg-secondary"
                  }`}
                >
                  {BAND_LABEL[k]}
                  <span className="num text-caption opacity-70">{counts[k]}</span>
                </button>
              ))}
            </div>
          </div>
          <div role="region" aria-label="Fleet list" tabIndex={0} className="-mx-5 max-h-[560px] overflow-y-auto">
            <table className="w-full text-body-sm">
              <thead className="sticky top-0 bg-surface-card">
                <tr className="border-b border-border text-left text-label text-fg-muted">
                  <th className="px-5 pb-2 font-medium">Vehicle</th>
                  <th className="pb-2 font-medium">Issue</th>
                  <th className="pb-2 pr-5 text-right font-medium">Severity</th>
                </tr>
              </thead>
              <tbody>
                {shown.length === 0 && (
                  <tr>
                    <td colSpan={3} className="px-5 py-8 text-center text-body-sm text-fg-muted">
                      No vehicle matches that search.
                    </td>
                  </tr>
                )}
                {shown.map((v) => (
                  <tr
                    key={v.vin}
                    // The row stays clickable for a mouse; the button in it is what the
                    // keyboard and a screen reader use (a <tr> cannot take focus).
                    onClick={() => setSelected(v.vin)}
                    className={`cursor-pointer border-b border-border/50 transition last:border-0 hover:bg-surface-inset/40 ${
                      selected === v.vin ? "bg-surface-inset shadow-[inset_3px_0_0_0_var(--color-accent)]" : ""
                    }`}
                  >
                    <td className="px-5 py-2.5">
                      <button
                        type="button"
                        aria-pressed={selected === v.vin}
                        onClick={(e) => { e.stopPropagation(); setSelected(v.vin); }}
                        className="block w-full rounded text-left"
                      >
                        <span className="flex items-center gap-2 font-medium text-fg">
                          {v.model}
                          {v.replayed && <Badge tone="accent">Real drive</Badge>}
                        </span>
                        <span className="block font-mono text-caption text-fg-muted">
                          {[v.vin, v.city].filter(Boolean).join(" · ")}
                        </span>
                      </button>
                    </td>
                    <td className="py-2.5 text-fg-tertiary">
                      {v.component ? (
                        <>
                          {v.component.replace(/_/g, " ")}
                          {v.days_to_failure != null && (
                            <span className="ml-1.5 text-caption text-fg-subtle">
                              ~{v.days_to_failure}d
                            </span>
                          )}
                          {v.days_to_failure != null && <EtaBar days={v.days_to_failure} severity={v.severity} />}
                        </>
                      ) : (
                        <span className="text-fg-subtle">—</span>
                      )}
                    </td>
                    <td className="py-2.5 pr-5 text-right">
                      <SeverityPill severity={v.severity} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="-mx-5 -mb-5 border-t border-border px-5 py-2.5 text-caption text-fg-muted">
            {pluralize(page.total ?? vehicles.length, "vehicle")}
            {shown.length !== vehicles.length && ` · showing ${shown.length}`}
          </p>
        </Card>

        {/* Keyed by car: a run still going when another car is picked must not land on it. */}
        {selected && (
          <VehicleDetail key={selected} vin={selected} canTrigger={can("agent:trigger")} onRan={refreshFleet} />
        )}
      </div>

      {can("prediction:read") && <ModelPerformance />}
    </div>
  );
}

const BAND_LABEL = { all: "All", urgent: "Urgent", watch: "To watch", healthy: "Healthy" };
const TONE_BG = { P1: "bg-p1", P2: "bg-p2", P3: "bg-p3" };

/** How much time is left on a flagged part, as a bar: a month or more is full,
 *  and an urgent one is a short red stub. Decoration — the days are in the text. */
function EtaBar({ days, severity }) {
  const pct = Math.max(6, Math.min(100, (days / 30) * 100));
  return (
    <div aria-hidden className="mt-1.5 h-1 w-24 overflow-hidden rounded-full bg-border">
      <div className={`stat-line h-full rounded-full ${TONE_BG[severity] ?? "bg-p3"}`} style={{ width: `${pct}%` }} />
    </div>
  );
}

/**
 * The fleet's shape and its clock: a stacked bar of how many are urgent, to
 * watch or healthy, and under it each flagged vehicle as a bar of days left on
 * its part, soonest first. It answers the question a fleet owner opens this page
 * to ask — what fails next, and how soon — without reading a table. A row selects
 * that vehicle, the same as clicking it in the list.
 */
function FailureHorizon({ vehicles, counts, selected, onSelect }) {
  const rows = vehicles
    .filter((v) => v.days_to_failure != null)
    .sort((a, b) => a.days_to_failure - b.days_to_failure)
    .slice(0, 8);
  if (rows.length === 0) return null;
  const total = Math.max(1, counts.all);

  return (
    <Card title="Failure horizon" subtitle="Days until each flagged part is predicted to fail — soonest first">
      <div
        aria-hidden
        className="flex h-2.5 overflow-hidden rounded-full bg-border"
      >
        <div className="stat-line bg-p1" style={{ width: `${(counts.urgent / total) * 100}%` }} />
        <div className="stat-line bg-p2" style={{ width: `${(counts.watch / total) * 100}%` }} />
        <div className="stat-line bg-ok" style={{ width: `${(counts.healthy / total) * 100}%` }} />
      </div>

      <ul className="mt-4 space-y-0.5">
        {rows.map((v) => {
          const pct = Math.max(3, Math.min(100, (v.days_to_failure / 30) * 100));
          return (
            <li key={v.vin}>
              <button
                type="button"
                onClick={() => onSelect(v.vin)}
                aria-label={`${v.model}: ${(v.component ?? "a part").replace(/_/g, " ")} in about ${pluralize(Math.round(v.days_to_failure), "day")}`}
                className={`grid w-full grid-cols-[120px_minmax(0,1fr)_64px] items-center gap-3 rounded-lg px-2 py-1.5 text-left transition-colors duration-150 hover:bg-surface-inset ${
                  selected === v.vin ? "bg-surface-inset" : ""
                }`}
              >
                <span className="truncate text-label font-medium text-fg-secondary">{v.model}</span>
                <span aria-hidden className="relative h-4 rounded-full bg-border/60">
                  <span className={`stat-line absolute inset-y-0 left-0 rounded-full ${TONE_BG[v.severity] ?? "bg-p3"}`} style={{ width: `${pct}%` }} />
                  <span
                    className={`absolute top-1/2 h-3 w-3 -translate-y-1/2 rounded-full border-2 border-surface-card ${TONE_BG[v.severity] ?? "bg-p3"}`}
                    style={{ left: `calc(${pct}% - 6px)` }}
                  />
                </span>
                <span className="num text-right text-label text-fg-muted">{`${Math.round(v.days_to_failure)} d`}</span>
              </button>
            </li>
          );
        })}
      </ul>

      {/* The axis: today on the left, a month out on the right. */}
      <div aria-hidden className="mt-1 grid grid-cols-[120px_minmax(0,1fr)_64px] gap-3 px-2 text-caption text-fg-subtle">
        <span />
        <span className="flex justify-between"><span>today</span><span>1 week</span><span>2 weeks</span><span>3 weeks</span><span>30 days+</span></span>
        <span />
      </div>
    </Card>
  );
}

/** The M1/M2/M4 comparison tables the training scripts actually wrote — read
 * straight from ml/artifacts/*.json, so this always matches the models the
 * fleet page's own predictions came from, not a description of them. M4 is
 * deliberately NOT rendered as a metrics table: its own artifact is labelled
 * "NOT demo-ready" (recall is at noise level — see the note), and showing
 * that as if it were a working result would misrepresent it. */
function ModelPerformance() {
  const [metrics, setMetrics] = useState(null);

  useEffect(() => {
    api.get("/api/models/metrics").then(setMetrics).catch(() => setMetrics({}));
  }, []);

  if (!metrics) {
    return (
      <Card title="Model performance">
        <Skeleton className="h-40 w-full" />
      </Card>
    );
  }
  const m1 = metrics.m1_metrics;
  const m2 = metrics.m2_metrics;
  const m4 = metrics.m4_metrics;
  if (!m1 && !m2 && !m4) return null;

  return (
    <Card title="Model performance" subtitle="Read from the training run's own artifacts — not a claim, a receipt">
      <div className="grid gap-5 lg:grid-cols-2">
        {m1 && (
          <div>
            <h3 className="text-label font-semibold text-fg-secondary">
              M1 — health classifier <span className="font-normal text-fg-muted">({m1.n_train} train / {m1.n_test} test)</span>
            </h3>
            <table className="mt-2.5 w-full text-label">
              <thead>
                <tr className="border-b border-border text-left text-label text-fg-muted">
                  <th className="pb-1.5 font-medium">Model</th>
                  <th className="pb-1.5 text-right font-medium">Accuracy</th>
                  <th className="pb-1.5 text-right font-medium">F1 (macro)</th>
                </tr>
              </thead>
              <tbody>
                {m1.comparison_table.map((r) => (
                  <tr key={r.model} className="border-b border-border/50 last:border-0">
                    <td className="py-1.5 text-fg-secondary">
                      {r.model}
                      {r.model === m1.model && <Badge tone="accent">production</Badge>}
                    </td>
                    <td className="num py-1.5 text-right text-fg-tertiary">{(r.accuracy * 100).toFixed(1)}%</td>
                    <td className="num py-1.5 text-right text-fg-tertiary">{r.f1_macro.toFixed(3)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {m1.shap_top_features?.length > 0 && (
              <p className="mt-2.5 text-caption text-fg-muted">
                Weighs most on: {m1.shap_top_features.slice(0, 4).map((f) => featureLabel(f.feature)).join(", ")}
              </p>
            )}
          </div>
        )}

        {m2 && (
          <div>
            <h3 className="text-label font-semibold text-fg-secondary">M2 — component &amp; time-to-failure</h3>
            <div className="mt-2.5">
              <StatStrip bare items={[
                { value: `${(m2.component_classifier.accuracy * 100).toFixed(1)}%`, label: "Component accuracy" },
                { value: `±${m2.progress_regressor.mae_days_equivalent.toFixed(1)}d`, label: "Days-to-failure error (MAE)" },
              ]} />
            </div>
            <p className="mt-2.5 text-caption leading-relaxed text-fg-muted">
              Severity rule: <code className="rounded bg-surface-inset/60 px-1 py-0.5 text-fg-tertiary">{m2.severity_rule}</code>
            </p>
          </div>
        )}
      </div>

      {m4 && (
        <div className="mt-4 rounded-lg border border-border bg-surface-inset/30 px-3.5 py-3 text-caption leading-relaxed text-fg-muted">
          {/* Reviewed wording. The artifact's own note is written for the team
              ("Do NOT put this number on a slide") and is not product copy. */}
          <span className="font-semibold text-fg-tertiary">M4 — anomaly detector: </span>
          not used to raise alerts. In its evaluation, healthy and faulty vehicles score almost the
          same: how hard a vehicle works moves the score as much as wear does. It needs load-adjusted
          features before it can stand on its own.
        </div>
      )}
    </Card>
  );
}

/** The chart in one sentence, for a screen reader (WCAG 1.1.1). */
function chartSummary(series) {
  const span = (key, label, unit) => {
    const values = series.map((r) => r[key]).filter((v) => typeof v === "number");
    if (!values.length) return null;
    return `${label} from ${values[0].toFixed(1)} to ${values[values.length - 1].toFixed(1)} ${unit}`;
  };
  const parts = [span("coolant_temp", "Coolant temperature", "°C"), span("battery_voltage", "battery voltage", "V")].filter(Boolean);
  return parts.length ? `${parts.join(" and ")}, over the last 4 hours` : "No readings in this window";
}

function VehicleDetail({ vin, canTrigger, onRan }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [running, setRunning] = useState(false);
  const [runResult, setRunResult] = useState(null);
  const [chatOpen, setChatOpen] = useState(false);
  const { night } = useThemeMode();

  useEffect(() => {
    setData(null);
    setError(null);
    setRunResult(null);
    api.get(`/api/vehicle/${vin}`)
      .then(setData)
      .catch((e) => setError(e instanceof ApiError ? e.message : String(e)));
  }, [vin]);

  async function triggerRun() {
    setRunning(true);
    setRunResult(null);
    try {
      const res = await api.post("/api/runs/trigger", { vin, trigger: "manual", wait: true });
      setRunResult(res);
      api.get(`/api/vehicle/${vin}`).then(setData).catch(() => {});
      onRan?.();
    } catch (e) {
      setRunResult({ error: e.message || String(e) });
    } finally {
      setRunning(false);
    }
  }

  if (error) return <Card title="Vehicle"><Empty>{error}</Empty></Card>;
  if (!data) return <Card title="Vehicle"><Empty>Loading {vin}…</Empty></Card>;

  const { vehicle, series, predictions, maintenance_history, dtc_codes } = data;
  const flagged = predictions.find((p) => p.severity) ?? null;

  return (
    <div className="space-y-5">
      <Card
        title={vehicle.model}
        subtitle={[
          vin,
          vehicle.replayed ? vehicle.variant : null,
          vehicle.plant,
          vehicle.batch_id ? `batch ${vehicle.batch_id}` : null,
        ].filter(Boolean).join(" · ")}
        right={
          <div className="flex items-center gap-2">
            <button
              onClick={() => setChatOpen(true)}
              className="rounded-lg border border-border px-3 py-1.5 text-label font-semibold text-fg-secondary transition duration-150 hover:border-accent/50 hover:text-accent-ink active:scale-[0.97]"
            >
              Chat with assistant
            </button>
            {canTrigger && (
              <button
                onClick={triggerRun}
                disabled={running}
                className="rounded-lg bg-accent-deep px-3 py-1.5 text-label font-semibold text-white transition duration-150 hover:bg-accent-ink active:scale-[0.97] disabled:opacity-50 disabled:active:scale-100"
              >
                {running ? (
                  <span className="inline-flex items-center gap-1.5">
                    <span className="h-1.5 w-1.5 rounded-full bg-white pulse-soft" /> Running agents…
                  </span>
                ) : "Run agent analysis"}
              </button>
            )}
          </div>
        }
      >
        <StatStrip bare items={[
          // A replayed log has no odometer reading; its stored 0 is a placeholder.
          { value: vehicle.odometer != null && !vehicle.replayed ? `${vehicle.odometer.toLocaleString("en-IN")} km` : "—", label: "Odometer" },
          { value: vehicle.city ?? "—", label: "City" },
          { value: dtc_codes.length, label: "Active trouble codes", tone: dtc_codes.length ? "warn" : "good" },
        ]} />

        {vehicle.replayed && (
          <p className="mt-4 rounded-lg border border-border bg-surface-inset/40 px-4 py-3 text-label text-fg-secondary">
            A real car's recorded drive, replayed from a public dataset. It is read only
            through an OBD-II port, so brake pads and the oil pump are not checked: they
            need sensors that port does not give.
          </p>
        )}

        {runResult && (
          <div className="mt-4 rounded-lg border border-border bg-surface-inset/40 px-4 py-3 text-label">
            {runResult.error ? (
              <span className="text-p1">{runResult.error}</span>
            ) : (
              <>
                <span className="font-semibold text-fg">
                  Master-graph run {runResult.status}
                </span>
                <span className="ml-2 text-fg-muted">job {runResult.job_id}</span>
                {runResult.result && (
                  <pre className="mt-2 max-h-40 overflow-auto whitespace-pre-wrap text-caption text-fg-muted">
                    {JSON.stringify(runResult.result, null, 2)}
                  </pre>
                )}
              </>
            )}
          </div>
        )}
      </Card>

      {/* The vehicle as a 3D twin, the flagged part glowing where it is. It is a
          generic model, so it shows which part, not the exact body. */}
      <Card
        title="Digital twin"
        subtitle={flagged ? `${flagged.component.replace(/_/g, " ")} is the part to watch` : "Nothing flagged — every part is watched"}
        className="overflow-hidden"
      >
        <div aria-hidden>
          <TwinScene
            key={night ? "night" : "day"}
            className="-mx-5 -mb-5 h-[300px]"
            part={flagged?.component ?? null}
            severity={flagged?.severity ?? null}
            caption={flagged ? `${flagged.component.replace(/_/g, " ")}${flagged.days_to_failure != null ? ` · ~${Math.round(flagged.days_to_failure)} d` : ""}` : ""}
          />
        </div>
      </Card>

      <Card title="Telemetry" subtitle="Coolant temp (°C) and battery voltage (V), last 4h">
        {series.length === 0 ? (
          <Empty>No telemetry published in this window.</Empty>
        ) : (
          <div className="h-56" role="img" aria-label={chartSummary(series)}>
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={series}>
                <CartesianGrid stroke={CHART.grid} strokeDasharray="3 3" vertical={false} />
                <XAxis
                  dataKey="ts"
                  tickFormatter={(t) => new Date(t).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
                  stroke={CHART.axis} fontSize={11} tickLine={false} axisLine={false}
                  minTickGap={40}
                />
                <YAxis yAxisId="temp" stroke={CHART.series.temp} fontSize={11} tickLine={false} axisLine={false} width={32} />
                <YAxis yAxisId="volt" orientation="right" stroke={CHART.series.volt} fontSize={11} tickLine={false} axisLine={false} width={32} />
                <Tooltip
                  contentStyle={CHART.tooltip}
                  labelFormatter={(t) => new Date(t).toLocaleString()}
                />
                <Line yAxisId="temp" type="monotone" dataKey="coolant_temp" stroke={CHART.series.temp} dot={false} strokeWidth={1.5} name="Coolant °C" />
                <Line yAxisId="volt" type="monotone" dataKey="battery_voltage" stroke={CHART.series.volt} dot={false} strokeWidth={1.5} name="Battery V" />
              </LineChart>
            </ResponsiveContainer>
          </div>
        )}
      </Card>

      <div className="grid gap-5 md:grid-cols-2">
        <Card title="Predictions" subtitle="Latest run per component">
          {predictions.length === 0 ? (
            <Empty>No active predictions — healthy.</Empty>
          ) : (
            <ul className="space-y-2">
              {predictions.map((p) => (
                <li key={p.component} className="flex items-center justify-between rounded-lg border border-border bg-surface-inset/40 px-3 py-2 text-label">
                  <div>
                    <div className="font-medium text-fg">{p.component.replace(/_/g, " ")}</div>
                    <div className="text-fg-muted">
                      {(p.failure_prob * 100).toFixed(0)}% prob
                      {p.days_to_failure != null && ` · ~${p.days_to_failure}d`}
                    </div>
                  </div>
                  <SeverityPill severity={p.severity} />
                </li>
              ))}
            </ul>
          )}
        </Card>

        <Card title="Service history" subtitle="Most recent 10 records">
          {maintenance_history.length === 0 ? (
            <Empty>No service history yet.</Empty>
          ) : (
            <ul className="space-y-2">
              {maintenance_history.map((h, i) => (
                <li key={i} className="rounded-lg border border-border bg-surface-inset/40 px-3 py-2 text-label">
                  <div className="flex items-center justify-between">
                    <span className="font-medium text-fg">{h.service_type}</span>
                    <span className="text-fg-muted">{formatDate(h.date)}</span>
                  </div>
                  {h.components_replaced?.length > 0 && (
                    <div className="mt-1 flex flex-wrap gap-1">
                      {h.components_replaced.map((c) => (
                        <Badge key={c} tone="slate">{c.replace(/_/g, " ")}</Badge>
                      ))}
                    </div>
                  )}
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>

      {chatOpen && <ChatModal vin={vin} onClose={() => setChatOpen(false)} />}
    </div>
  );
}

/** Owner-facing labels for the agent that produced a turn. Asking a question
 *  routes through TWO agents — the Diagnosis Agent is the only one allowed to
 *  read telemetry (config/agent_policy.yaml), so it gathers and the engagement
 *  agent speaks — and the badge is how that delegation is visible on screen
 *  rather than only in the audit log. */
const AGENT_LABELS = {
  customer_engagement_agent: "Engagement",
  scheduling_agent: "Scheduling",
  diagnosis_agent: "Diagnosis",
  master_agent: "Master",
};

/** A real conversation, not a script: every turn here comes from
 * /api/chat/start|reply, which runs the actual Customer Engagement Agent's
 * strategy sequence, the LLM intent router and the objection classifier
 * against whatever you type — the same config/strategies.yaml logic a live
 * voice call would use, just typed instead of spoken. Questions are answered
 * from real telemetry, fault codes and service history; accepting for real
 * books a real appointment. */
function ChatModal({ vin, onClose }) {
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState(null);
  const [note, setNote] = useState(null);
  const [session, setSession] = useState(null); // {run_id, plan, offered_slots, objections_handled}
  const [done, setDone] = useState(false);
  const [booking, setBooking] = useState(null);
  const [resumed, setResumed] = useState(false);
  const bottomRef = useRef(null);

  const load = useCallback((restart) => {
    setBusy(true);
    setError(null);
    setNote(null);
    if (restart) {
      setMessages([]);
      setDone(false);
      setBooking(null);
    }
    api.post("/api/chat/start", { vin, restart })
      .then((res) => {
        if (res.note) {
          setNote(res.note);
          setDone(true);
          return;
        }
        setMessages(res.turns);
        setResumed(Boolean(res.resumed));
        setBooking(res.booking ?? null);
        setDone(Boolean(res.done));
        setSession({ run_id: res.run_id, plan: res.plan, offered_slots: res.offered_slots, objections_handled: res.objections_handled });
      })
      .catch((e) => setError(e.message || String(e)))
      .finally(() => setBusy(false));
  }, [vin]);

  useEffect(() => { load(false); }, [load]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, busy]);

  async function send() {
    const text = input.trim();
    if (!text || busy || done || !session) return;
    setInput("");
    setMessages((m) => [...m, { role: "user", text }]);
    setBusy(true);
    try {
      const res = await api.post("/api/chat/reply", {
        vin, run_id: session.run_id, plan: session.plan, message: text,
        offered_slots: session.offered_slots, objections_handled: session.objections_handled,
      });
      // Stamp the routed intent back onto the message that caused it, so the
      // classification is shown against the words that produced it rather than
      // floating above an unrelated reply.
      setMessages((m) => {
        const next = [...m];
        for (let i = next.length - 1; i >= 0; i--) {
          if (next[i].role === "user") {
            next[i] = { ...next[i], intent: res.intent, intentSource: res.intent_source };
            break;
          }
        }
        return [...next, ...res.turns];
      });
      setSession({ run_id: res.run_id, plan: res.plan, offered_slots: res.offered_slots, objections_handled: res.objections_handled });
      if (res.done) { setDone(true); setBooking(res.booking); }
    } catch (e) {
      setMessages((m) => [...m, { role: "system", text: e.message || String(e) }]);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog
      title="AutoSaarthi Assistant"
      onClose={onClose}
      className="h-[600px] max-w-md"
      header={
        <div className="flex items-center gap-2.5">
          <div aria-hidden className="flex h-7 w-7 items-center justify-center rounded-full bg-accent/20 text-accent-ink">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z"></path></svg>
          </div>
          <div>
            <h2 className="text-body-sm font-semibold text-fg-strong">AutoSaarthi Assistant</h2>
            <p className="text-caption text-fg-muted">Customer engagement agent · {vin}</p>
          </div>
        </div>
      }
      actions={messages.length > 0 && (
        <button
          type="button"
          onClick={() => load(true)}
          disabled={busy}
          className="rounded-md px-2 py-1 text-caption text-fg-muted transition hover:bg-surface-inset hover:text-fg-secondary disabled:opacity-40"
          title="Close this conversation and begin a new one"
        >
          Start over
        </button>
      )}
    >

        <div className="flex-1 space-y-2.5 overflow-y-auto p-4">
          {error && <Empty icon="search">{error}</Empty>}
          {note && <Empty icon="inbox">{note}</Empty>}
          {resumed && messages.length > 0 && (
            <p className="pb-1 text-center text-caption text-fg-subtle">
              Continuing your earlier conversation
            </p>
          )}
          {messages.map((m, i) => (
            <div key={i} className={`flex ${m.role === "user" ? "justify-end" : "justify-start"}`}>
              <div
                className={`max-w-[80%] rounded-2xl px-3.5 py-2.5 text-body-sm leading-relaxed ${
                  m.role === "user"
                    ? "rounded-br-sm bg-accent text-white"
                    : m.role === "system"
                    ? "rounded-bl-sm border border-p1/30 bg-p1/10 text-p1"
                    : "rounded-bl-sm border border-border bg-surface-inset/60 text-fg"
                }`}
              >
                {(m.strategy || m.source || m.agent) && (
                  <div className="mb-1 flex flex-wrap items-center gap-1.5 font-mono text-caption">
                    {m.agent && AGENT_LABELS[m.agent] && (
                      <span className="rounded bg-surface-inset-strong/70 px-1 py-px text-fg-tertiary" title={m.agent}>
                        {AGENT_LABELS[m.agent]}
                      </span>
                    )}
                    {m.strategy && <span className="text-accent-ink">{m.strategy}</span>}
                    {m.source && m.source !== "policy" && (
                      <span
                        className={`rounded px-1 py-px normal-case tracking-normal ${
                          m.source === "demo_fixture" || m.source === "static_fallback"
                            ? "bg-surface-inset-strong/60 text-fg-muted"
                            : "bg-ok/15 text-ok"
                        }`}
                        title={
                          m.source === "demo_fixture" || m.source === "static_fallback"
                            ? "Templated fixture text, not a live model call"
                            : `Live model call (${m.source})`
                        }
                      >
                        {m.source === "demo_fixture" || m.source === "static_fallback" ? "template" : `live · ${m.source}`}
                      </span>
                    )}
                    {m.grounded_in > 0 && (
                      <span
                        className="rounded bg-p3/15 px-1 py-px normal-case tracking-normal text-p3"
                        title="Answered only from facts read out of this vehicle's own telemetry, fault codes and service history"
                      >
                        {m.grounded_in} facts
                      </span>
                    )}
                  </div>
                )}
                {m.role === "user" && m.intent && (
                  <div className="mb-1 text-right font-mono text-caption text-white/60"
                       title={`Routed by ${m.intentSource === "llm" ? "the live intent classifier" : "the deterministic fallback"}`}>
                    {m.intent}{m.intentSource === "llm" ? "" : " · fallback"}
                  </div>
                )}
                {m.text}
              </div>
            </div>
          ))}
          {busy && (
            <div className="flex justify-start">
              <div className="flex items-center gap-1.5 rounded-2xl rounded-bl-sm border border-border bg-surface-inset/60 px-3.5 py-2.5">
                <span className="h-1.5 w-1.5 rounded-full bg-fg-muted pulse-soft" />
                <span className="h-1.5 w-1.5 rounded-full bg-fg-muted pulse-soft" style={{ animationDelay: "150ms" }} />
                <span className="h-1.5 w-1.5 rounded-full bg-fg-muted pulse-soft" style={{ animationDelay: "300ms" }} />
              </div>
            </div>
          )}
          {done && booking && (
            <div className={`rounded-lg border px-3.5 py-2.5 text-center text-label font-medium ${
              booking.booked ? "border-ok/40 bg-ok/10 text-ok" : "border-p2/40 bg-p2/10 text-p2"
            }`}>
              {booking.booked ? `✓ Appointment ${booking.appointment_id} confirmed` : booking.reason || "Couldn't complete the booking"}
            </div>
          )}
          <div ref={bottomRef} />
        </div>

        <div className="flex items-center gap-2 border-t border-border p-3">
          <input
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && send()}
            disabled={busy || done || !session}
            aria-label="Message to the assistant"
            placeholder={done ? "Conversation ended" : "Ask a question, or reply…"}
            className="flex-1 rounded-lg border border-border-strong bg-surface-page px-3 py-2 text-body-sm text-fg-strong outline-none placeholder:text-fg-subtle focus:border-accent/60 disabled:opacity-50"
          />
          <button
            onClick={send}
            aria-label="Send"
            disabled={busy || done || !input.trim() || !session}
            className="rounded-lg bg-accent-deep px-3.5 py-2 text-white transition duration-150 hover:bg-accent-ink active:scale-95 disabled:opacity-40"
          >
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round"><path d="M22 2L11 13" /><path d="M22 2l-7 20-4-9-9-4 20-7z" /></svg>
          </button>
        </div>
    </Dialog>
  );
}
