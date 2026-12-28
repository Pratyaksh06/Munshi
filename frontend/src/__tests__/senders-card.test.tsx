// Adding and removing the addresses a bank sends alerts from.
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("../api", async (importOriginal) => {
  const real = await importOriginal<typeof import("../api")>();
  return { ...real, api: { ...real.api, senders: vi.fn(), addSender: vi.fn(), removeSender: vi.fn() } };
});

const { api } = await import("../api");
const { SendersCard } = await import("../features/sources");
const mocked = <T,>(fn: T) => fn as unknown as ReturnType<typeof vi.fn>;
const added = { address: "alerts@examplebank.test", bank: "Example Bank" };
const type = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("alert addresses card", () => {
  it("says so when none is added, and adds what is typed", async () => {
    mocked(api.senders).mockResolvedValue({ items: [] });
    mocked(api.addSender).mockResolvedValue({ items: [added] });
    render(<SendersCard />);
    expect(await screen.findByText(/No address added yet/)).toBeTruthy();
    type("Bank name", " Example Bank ");
    type("Alert email address", added.address);
    fireEvent.click(screen.getByRole("button", { name: "Add" }));
    await vi.waitFor(() => expect(api.addSender).toHaveBeenCalledWith(added));
  });

  it("removes an address, and shows why one was refused", async () => {
    mocked(api.senders).mockResolvedValue({ items: [added] });
    mocked(api.removeSender).mockResolvedValue({ items: [] });
    mocked(api.addSender).mockRejectedValue(new Error("That would match everyone's mail."));
    render(<SendersCard />);
    fireEvent.click(await screen.findByRole("button", { name: `Remove ${added.address}` }));
    await vi.waitFor(() => expect(api.removeSender).toHaveBeenCalledWith(added.address));
    await vi.waitFor(() => expect((screen.getByRole("button", { name: "Add" }) as HTMLButtonElement).disabled).toBe(false));
    type("Bank name", "Mine");
    type("Alert email address", "@gmail.com");
    fireEvent.click(screen.getByRole("button", { name: "Add" }));
    expect((await screen.findByRole("alert")).textContent).toContain("everyone's mail");
  });
});
