import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const logout = vi.fn();
vi.mock("../../auth/AuthContext.jsx", () => ({ useAuth: () => ({ logout }) }));
vi.mock("../../api.js", () => ({
  api: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), del: vi.fn() },
}));

const { api } = await import("../../api.js");
const { AddCarForm, CarsCard, DeleteAccountCard, Onboarding, ProfileCard } = await import("./OwnerAccount.jsx");

const PROFILE = {
  name: "New owner", needs_name: true, phone: "+919811820044", email: null, language: "english",
  preferred_centre: null, consent_push: true, consent_voice: false,
};

beforeEach(() => {
  for (const f of Object.values(api)) f.mockReset();
  logout.mockReset();
  api.get.mockImplementation((path) => {
    if (path === "/api/centers") return Promise.resolve({ centers: [{ id: "SC-PUN-01", name: "Western Auto", city: "Pune" }] });
    if (path === "/api/me/profile") return Promise.resolve(PROFILE);
    if (path === "/api/me/cars") return Promise.resolve({ cars: [] });
    return Promise.reject(new Error(`unexpected GET ${path}`));
  });
});

const type = (label, value) => fireEvent.change(screen.getByLabelText(label, { exact: false }), { target: { value } });

describe("adding a car", () => {
  it("sends the details as numbers where they are numbers", async () => {
    const onAdded = vi.fn();
    api.post.mockResolvedValue({ vin: "MA3FJEB1S00123456" });
    render(<AddCarForm onAdded={onAdded} />);
    type("VIN", "ma3fjeb1s00123456");
    type("Make", "Maruti Suzuki");
    type("Model", "Swift");
    type("Year", "2021");
    type("Odometer", "23000");
    fireEvent.submit(screen.getByRole("form", { name: "Add a car" }));
    await waitFor(() => expect(onAdded).toHaveBeenCalled());
    expect(api.post).toHaveBeenCalledWith("/api/me/cars", expect.objectContaining({
      vin: "ma3fjeb1s00123456", make: "Maruti Suzuki", model: "Swift", year: 2021,
      odometer_km: 23000, registration_no: null,
    }));
  });

  it("shows the server's reason when the car cannot be added", async () => {
    api.post.mockRejectedValue(new Error("this car is registered to another owner"));
    render(<AddCarForm />);
    type("VIN", "MA3FJEB1S00123456");
    type("Make", "Tata");
    type("Model", "Nexon");
    fireEvent.submit(screen.getByRole("form", { name: "Add a car" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/another owner/);
  });
});

describe("the garage", () => {
  it("lets the owner remove only cars they added", async () => {
    api.get.mockImplementation((path) => path === "/api/me/cars"
      ? Promise.resolve({ cars: [
        { vin: "AAAAAAAAAAAAAAAA1", make: "Kia", model: "Seltos", added_by_you: true },
        { vin: "BBBBBBBBBBBBBBBB2", make: "Mahindra", model: "Bolero", added_by_you: false },
      ] })
      : Promise.resolve({ centers: [] }));
    render(<CarsCard />);
    expect(await screen.findByText("Kia Seltos")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Remove" })).toHaveLength(1);
    expect(screen.getByText(/from your service centre/)).toBeInTheDocument();
  });
});

describe("the profile", () => {
  it("asks a new owner for their name instead of showing the placeholder", async () => {
    render(<ProfileCard profile={PROFILE} />);
    expect(screen.getByLabelText("Name")).toHaveValue("");
    expect(screen.getByLabelText(/mobile number/i)).toHaveAttribute("readonly");
  });

  it("saves the changes and an empty centre as no preference", async () => {
    const onSaved = vi.fn();
    api.patch.mockResolvedValue({ ...PROFILE, name: "Asha", needs_name: false });
    render(<ProfileCard profile={PROFILE} onSaved={onSaved} />);
    type("Name", "  Asha ");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    expect(api.patch).toHaveBeenCalledWith("/api/me/profile", expect.objectContaining({
      name: "Asha", preferred_centre_id: null, consent_push: true, consent_voice: false,
    }));
  });
});

describe("deleting the account", () => {
  it("only deletes once the phrase is typed, then signs out", async () => {
    api.post.mockResolvedValue({ deleted: true });
    render(<DeleteAccountCard />);
    fireEvent.click(screen.getByRole("button", { name: /delete account/i }));
    const go = screen.getByRole("button", { name: "Delete my account" });
    expect(go).toBeDisabled();
    type("to confirm", "Delete my account");
    expect(go).toBeEnabled();
    fireEvent.click(go);
    await waitFor(() => expect(logout).toHaveBeenCalled());
    expect(api.post).toHaveBeenCalledWith("/api/me/delete", { confirm: "Delete my account" });
  });
});

describe("first run", () => {
  it("welcomes a new owner, asks their name and saves it with their first car", async () => {
    const onDone = vi.fn();
    api.post.mockResolvedValue({ vin: "MA3FJEB1S00123456" });
    api.patch.mockResolvedValue({});
    render(<Onboarding onDone={onDone} />);
    expect(screen.getByText(/welcome to autosaarthi/i)).toBeInTheDocument();
    fireEvent.change(await screen.findByLabelText("Your name"), { target: { value: "Ravi" } });
    type("VIN", "MA3FJEB1S00123456");
    type("Make", "Tata");
    type("Model", "Punch");
    fireEvent.submit(screen.getByRole("form", { name: "Add a car" }));
    await waitFor(() => expect(onDone).toHaveBeenCalled());
    expect(api.patch).toHaveBeenCalledWith("/api/me/profile", { name: "Ravi" });
  });
});
