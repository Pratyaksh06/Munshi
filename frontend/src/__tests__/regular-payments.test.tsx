// The regular payments card.
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { RegularPayment } from "../api";

vi.mock("../api", async (importOriginal) => {
  const real = await importOriginal<typeof import("../api")>();
  return { ...real, api: { ...real.api, regularPayments: vi.fn() } };
});

const { api } = await import("../api");
const { RegularPayments, statusText } = await import("../regular");

const row = (over: Partial<RegularPayment> = {}): RegularPayment => ({
  payee: "Netflix", category: "Subscriptions & software", cadence: "monthly", payments: 5, first: "2026-05-05", last: "2026-09-05",
  last_amount: 64900, usual_amount: 64900, fixed_amount: true, previous_amount: null, next_due: "2026-10-05",
  status: "on_time", monthly_cost: 64900, currency: "INR", ...over,
});
const mocked = api.regularPayments as unknown as ReturnType<typeof vi.fn>;

afterEach(cleanup);

describe("regular payments", () => {
  it("lists what repeats, with the rhythm and what changed", async () => {
    mocked.mockResolvedValue({ items: [row(), row({ payee: "Gym", cadence: "monthly", status: "late", previous_amount: 120000, last_amount: 150000 })], monthly_total: 214900 });
    render(<RegularPayments />);
    expect(await screen.findByText("Netflix")).toBeTruthy();
    expect(screen.getByText("Gym")).toBeTruthy();
    expect(screen.getAllByText("Every month").length).toBe(2);
    expect(screen.getByText(/^was /)).toBeTruthy();
  });

  it("shows nothing when nothing repeats", async () => {
    mocked.mockResolvedValue({ items: [], monthly_total: 0 });
    const { container } = render(<RegularPayments />);
    await vi.waitFor(() => expect(mocked).toHaveBeenCalled());
    await new Promise((r) => setTimeout(r, 10));
    expect(container.textContent).toBe("");
  });

  it("says plainly when a payment is late or has stopped", () => {
    expect(statusText(row({ status: "stopped" }))).toBe("Seems to have stopped");
    expect(statusText(row({ status: "late" }))).toMatch(/^Was due /);
    expect(statusText(row())).toMatch(/^Next /);
  });
});
