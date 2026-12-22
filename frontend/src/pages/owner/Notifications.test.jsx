import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../../api.js", () => ({ api: { get: vi.fn(), post: vi.fn() } }));

const { api } = await import("../../api.js");
const { default: NotificationsCard, when } = await import("./Notifications.jsx");

const NOW = new Date().toISOString();
let box;

beforeEach(() => {
  api.get.mockReset();
  api.post.mockReset();
  box = {
    unread: 1,
    notifications: [
      { id: 2, kind: "risk", title: "Water pump needs attention", body: "Tap to see why.",
        deeplink: "autosaarthi://evidence", created_at: NOW, read: false },
      { id: 1, kind: "booking_confirmed", title: "Service booked", body: "Western Auto, Pune · Tue 22 Dec, 10:00",
        deeplink: "autosaarthi://book", created_at: NOW, read: true },
    ],
  };
  api.get.mockImplementation(() => Promise.resolve(structuredClone(box)));
  api.post.mockImplementation((path, body) => {
    for (const n of box.notifications) if (!body.ids || body.ids.includes(n.id)) n.read = true;
    box.unread = box.notifications.filter((n) => !n.read).length;
    return Promise.resolve({ marked: 1 });
  });
});

describe("notifications", () => {
  it("lists what the owner was told, newest first, with the unread marked", async () => {
    render(<NotificationsCard />);
    expect(await screen.findByRole("button", { name: "Unread: Water pump needs attention" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Service booked" })).toBeInTheDocument();
    expect(screen.getByText("Western Auto, Pune · Tue 22 Dec, 10:00")).toBeInTheDocument();
    expect(screen.getByText("1 unread")).toBeInTheDocument();
  });

  it("opening one marks it read and says what it is about", async () => {
    const onOpen = vi.fn();
    render(<NotificationsCard onOpen={onOpen} />);
    fireEvent.click(await screen.findByRole("button", { name: "Unread: Water pump needs attention" }));
    await waitFor(() => expect(onOpen).toHaveBeenCalledWith(expect.objectContaining({ deeplink: "autosaarthi://evidence" })));
    expect(api.post).toHaveBeenCalledWith("/api/me/notifications/read", { ids: [2] });
    expect(await screen.findByRole("button", { name: "Water pump needs attention" })).toBeInTheDocument();
  });

  it("marks everything read at once", async () => {
    render(<NotificationsCard />);
    fireEvent.click(await screen.findByRole("button", { name: "Mark all read" }));
    expect(api.post).toHaveBeenCalledWith("/api/me/notifications/read", {});
    await waitFor(() => expect(screen.queryByRole("button", { name: "Mark all read" })).not.toBeInTheDocument());
  });

  it("an empty inbox says what will arrive there", async () => {
    box = { unread: 0, notifications: [] };
    render(<NotificationsCard />);
    expect(await screen.findByText(/You'll hear here when a part needs attention/)).toBeInTheDocument();
  });

  it("says how long ago, in words", () => {
    const now = new Date("2026-12-21T12:00:00Z");
    expect(when("2026-12-21T11:59:40Z", now)).toBe("just now");
    expect(when("2026-12-21T11:45:00Z", now)).toBe("15 min ago");
    expect(when("2026-12-21T09:00:00Z", now)).toBe("3 h ago");
  });
});
