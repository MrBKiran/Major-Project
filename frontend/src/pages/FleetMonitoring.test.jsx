/**
 * Fleet Monitoring, from the design critique:
 * - a vehicle could be chosen only by clicking its row (a <tr onClick>), not
 *   from the keyboard (WCAG 2.1.1);
 * - the model panel printed a training artifact's internal note — "Do NOT put
 *   this number on a slide" — and raw feature names;
 * - the telemetry chart had no text alternative (WCAG 1.1.1).
 */

import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const perms = vi.hoisted(() => new Set());
vi.mock("../auth/AuthContext.jsx", () => ({ useAuth: () => ({ can: (p) => perms.has(p) }) }));
vi.mock("../api.js", () => ({ api: { get: vi.fn(), post: vi.fn() }, ApiError: class extends Error {} }));
vi.mock("recharts", async (original) => {
  // jsdom has no layout: give the chart a size so it draws.
  const actual = await original();
  return { ...actual, ResponsiveContainer: ({ children }) => <div style={{ width: 600, height: 220 }}>{children}</div> };
});

const { api } = await import("../api.js");
const { default: FleetMonitoring } = await import("./FleetMonitoring.jsx");

const FLEET = {
  vehicles: [
    { vin: "KA03KL1008", model: "Thar", city: "Bengaluru", component: "oil_pump", days_to_failure: 1, severity: "P1" },
    { vin: "MH12AB1001", model: "Bolero", city: "Pune", component: null, days_to_failure: null, severity: null },
  ],
  page_counts: { at_risk: 1, p1: 1, healthy: 1 },
  page: { total: 2 },
  scope: { kind: "all", org: "AutoSaarthi Platform" },
};
const detail = (vin) => ({
  vehicle: { vin, model: vin === "KA03KL1008" ? "Thar" : "Bolero", plant: "Chakan", batch_id: "B1", odometer: 96200, city: "Pune" },
  series: [
    { ts: "2026-10-20T08:00:00Z", coolant_temp: 90.2, battery_voltage: 12.6 },
    { ts: "2026-10-20T09:00:00Z", coolant_temp: 104.1, battery_voltage: 12.1 },
  ],
  predictions: [], maintenance_history: [], dtc_codes: [],
});
const METRICS = {
  m1_metrics: {
    n_train: 1248, n_test: 312, model: "DecisionTree",
    comparison_table: [{ model: "DecisionTree", accuracy: 0.66, f1_macro: 0.656 }],
    shap_top_features: [{ feature: "dtc_count" }, { feature: "brake_fluid_pct_long_mean" }],
  },
  m4_metrics: { limitation: "Recall is at noise level ... Do NOT put this number on a slide." },
};

beforeEach(() => {
  perms.clear();
  perms.add("prediction:read");
  api.post.mockReset();
  api.get.mockReset().mockImplementation((path) => Promise.resolve(
    path === "/api/fleet" ? FLEET
      : path === "/api/models/metrics" ? METRICS
        : detail(path.split("/").pop())));
});

describe("choosing a vehicle", () => {
  it("works from the keyboard: each vehicle is a button", async () => {
    render(<FleetMonitoring />);
    const bolero = await screen.findByRole("button", { name: /Bolero.*MH12AB1001/ });
    bolero.focus();
    expect(bolero).toHaveFocus();
    fireEvent.click(bolero);
    await waitFor(() => expect(api.get).toHaveBeenCalledWith("/api/vehicle/MH12AB1001"));
    expect(bolero).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: /Thar.*KA03KL1008/ })).toHaveAttribute("aria-pressed", "false");
  });

  it("says how many vehicles the list holds, since it scrolls", async () => {
    render(<FleetMonitoring />);
    const list = await screen.findByRole("region", { name: "Fleet list" });
    expect(list).toHaveAttribute("tabindex", "0");
    expect(screen.getByText("2 vehicles")).toBeInTheDocument();
  });
});

describe("after an agent run", () => {
  it("reloads the car and the fleet list, which the run has just changed", async () => {
    perms.add("agent:trigger");
    api.post.mockResolvedValue({ outcome: "completed" });
    render(<FleetMonitoring />);
    const run = await screen.findByRole("button", { name: "Run agent analysis" });
    const calls = (path) => api.get.mock.calls.filter(([p]) => p === path).length;
    expect([calls("/api/vehicle/KA03KL1008"), calls("/api/fleet")]).toEqual([1, 1]);

    fireEvent.click(run);

    await waitFor(() => expect(calls("/api/vehicle/KA03KL1008")).toBe(2));
    expect(calls("/api/fleet")).toBe(2);
    expect(screen.getByRole("button", { name: /Thar.*KA03KL1008/ })).toHaveAttribute("aria-pressed", "true");
  });
});

describe("the model panel", () => {
  it("shows reviewed wording, not the artifact's internal note", async () => {
    render(<FleetMonitoring />);
    expect(await screen.findByText(/healthy and faulty vehicles score almost the same/i)).toBeInTheDocument();
    expect(screen.queryByText(/do not put this number on a slide/i)).not.toBeInTheDocument();
  });

  it("names what the model weighs in words", async () => {
    render(<FleetMonitoring />);
    expect(await screen.findByText(/trouble-code count, brake fluid level \(long-run average\)/)).toBeInTheDocument();
    expect(screen.queryByText(/brake fluid pct/)).not.toBeInTheDocument();
  });
});

describe("the telemetry chart", () => {
  it("has a text alternative saying what it shows", async () => {
    render(<FleetMonitoring />);
    const chart = await screen.findByRole("img", { name: /coolant temperature.*90\.2.*104\.1.*battery voltage.*12\.6.*12\.1/i });
    expect(within(chart.parentElement).queryByText(/./)).toBeDefined();
  });
});

describe("a real car replayed from a public log", () => {
  const REAL = {
    vin: "REAL-CAROBD-01", model: "Etios", city: null, component: null,
    days_to_failure: null, severity: null, replayed: true,
  };
  const realDetail = {
    vehicle: {
      vin: REAL.vin, model: "Etios", variant: "Real drive replayed (carOBD)", oem: "Toyota",
      plant: null, batch_id: null, odometer: 0, city: null, replayed: true,
    },
    series: [{ ts: "2026-10-20T08:00:00Z", coolant_temp: 84, battery_voltage: 13.7 }],
    predictions: [], maintenance_history: [], dtc_codes: [],
  };

  beforeEach(() => {
    api.get.mockReset().mockImplementation((path) => Promise.resolve(
      path === "/api/fleet" ? { ...FLEET, vehicles: [REAL, ...FLEET.vehicles], page: { total: 3 } }
        : path === "/api/models/metrics" ? METRICS
          : path === `/api/vehicle/${REAL.vin}` ? realDetail
            : detail(path.split("/").pop())));
  });

  it("is marked as a real drive in the list, with no empty city", async () => {
    render(<FleetMonitoring />);
    const row = await screen.findByRole("button", { name: /Etios.*Real drive.*REAL-CAROBD-01/ });
    expect(row).not.toHaveTextContent(/·\s*$/);
    expect(row).not.toHaveTextContent("null");
  });

  it("says where its data came from, and never prints a missing plant or batch", async () => {
    render(<FleetMonitoring />);
    fireEvent.click(await screen.findByRole("button", { name: /Etios/ }));
    expect(await screen.findByText("REAL-CAROBD-01 · Real drive replayed (carOBD)")).toBeInTheDocument();
    expect(screen.queryByText(/null|batch undefined/)).toBeNull();
    expect(screen.getByText(/replayed from a public dataset/)).toBeInTheDocument();
    expect(screen.getByText(/brake pads and the oil pump are not checked/)).toBeInTheDocument();
  });

  it("does not show its placeholder odometer as a reading", async () => {
    render(<FleetMonitoring />);
    fireEvent.click(await screen.findByRole("button", { name: /Etios/ }));
    await screen.findByText(/replayed from a public dataset/);
    expect(screen.queryByText("0 km")).toBeNull();
  });

  it("leaves a demo vehicle's line as it was", async () => {
    render(<FleetMonitoring />);
    fireEvent.click(await screen.findByRole("button", { name: /Bolero/ }));
    expect(await screen.findByText("MH12AB1001 · Chakan · batch B1")).toBeInTheDocument();
    expect(screen.queryByText(/replayed from a public dataset/)).toBeNull();
  });
});
