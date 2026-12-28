// Review inbox and transaction drawer.
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Meta, Txn, TxnDetail } from "../api";

vi.mock("../api", async (importOriginal) => {
  const real = await importOriginal<typeof import("../api")>();
  return {
    ...real,
    api: {
      ...real.api,
      transaction: vi.fn(),
      updateTransaction: vi.fn(),
      review: vi.fn(),
    },
  };
});

const { api } = await import("../api");
const { Review } = await import("../features/review");
const { TxnDrawer } = await import("../features/txn-drawer");

const meta: Meta = {
  txn_types: { expense: "Expense", income: "Income", family: "Family transfer", unclassified: "Needs classification" },
  expense_categories: ["Groceries", "Fuel"], income_categories: ["Other income"], investment_categories: [],
  spend_groups: [{ group: "Food", categories: ["Groceries"] }, { group: "Travel", categories: ["Fuel"] }],
  family_purposes: { gift_given: "Gift / support you gave", gift_received: "Gift you received", unclassified: "Not classified yet" },
  loan_purposes: { loan_given: "Temporary loan you gave", unclassified: "Not classified yet" },
  people: [{ id: 2, name: "Asha", relationship: "mother", bank_names: [], suggested: false, evidence: null }],
  accounts: [], today: "2026-10-15",
};

function txn(over: Partial<TxnDetail> = {}): TxnDetail {
  return {
    key: "k1", date: "2026-10-02T10:00:00+05:30", time_known: true, direction: "credit", amount: 1_200_000, currency: "INR",
    rail: "upi", reference: null, counterparty: "RAHUL MEHTA", status: "posted", txn_type: "unclassified",
    category: null, purpose: null, person_id: null, person: null, account: null, needs_review: true,
    review_reason: "What is this money from Rahul Mehta?", knowledge: "inferred", note: null, linked_key: null,
    explanation: ["Large amount received from a person."], evidence: [], manual: false, bank_counterparty: null, story: null, ...over,
  };
}

const mocked = <T,>(fn: T) => fn as unknown as ReturnType<typeof vi.fn>;

beforeEach(() => {
  vi.clearAllMocks();
});
afterEach(cleanup);

describe("transaction drawer", () => {
  it("offers no 'Looks right' for money of unknown type", async () => {
    mocked(api.transaction).mockResolvedValue(txn());
    render(<TxnDrawer txnKey="k1" meta={meta} onClose={() => {}} />);
    await screen.findByText("What is it?");
    expect(screen.queryByRole("button", { name: "Looks right" })).toBeNull();
  });

  it("shows 'Looks right' once the type is known", async () => {
    mocked(api.transaction).mockResolvedValue(txn({ txn_type: "expense", category: "Groceries" }));
    render(<TxnDrawer txnKey="k1" meta={meta} onClose={() => {}} />);
    expect(await screen.findByRole("button", { name: "Looks right" })).toBeTruthy();
  });

  it("can undo 'Not a real transaction'", async () => {
    mocked(api.transaction).mockResolvedValue(txn({ status: "void" }));
    mocked(api.updateTransaction).mockResolvedValue(txn({ status: "posted" }));
    render(<TxnDrawer txnKey="k1" meta={meta} onClose={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: /Undo: it's a real transaction/ }));
    expect(api.updateTransaction).toHaveBeenCalledWith("k1", expect.objectContaining({ void: false }));
    expect(await screen.findByText("What is it?")).toBeTruthy();
  });

  it("sends nothing until Save (A11Y-02)", async () => {
    mocked(api.transaction).mockResolvedValue(txn());
    mocked(api.updateTransaction).mockResolvedValue(txn({ txn_type: "expense" }));
    render(<TxnDrawer txnKey="k1" meta={meta} onClose={() => {}} />);
    const select = (await screen.findByLabelText("What is it?")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: "income" } });
    fireEvent.change(select, { target: { value: "expense" } });
    expect(api.updateTransaction).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(api.updateTransaction).toHaveBeenCalledTimes(1);
    expect(api.updateTransaction).toHaveBeenCalledWith("k1", expect.objectContaining({ txn_type: "expense" }));
  });

  it("moves focus into the drawer (A11Y-01)", async () => {
    mocked(api.transaction).mockResolvedValue(txn());
    render(<TxnDrawer txnKey="k1" meta={meta} onClose={() => {}} />);
    await screen.findByText("What is it?");
    expect(document.activeElement?.closest(".drawer")).not.toBeNull();
  });
});

describe("review inbox", () => {
  const item: Txn & { explanation: string[] } = { ...txn(), story: null, explanation: [] };

  it("keeps the card and shows the error when saving fails", async () => {
    mocked(api.review).mockResolvedValue({ items: [item] });
    mocked(api.updateTransaction).mockRejectedValue(new Error("database is locked"));
    render(<Review meta={meta} openTxn={() => {}} />);
    const button = await screen.findByRole("button", { name: "Gift" });
    await act(async () => { fireEvent.click(button); });
    expect(await screen.findByRole("alert")).toHaveProperty("textContent", "Not saved: database is locked");
    expect(button.closest("article")?.className).not.toContain("leaving");
  });

  it("asks for the purpose after a family member is picked", async () => {
    mocked(api.review).mockResolvedValue({ items: [item] });
    mocked(api.updateTransaction).mockResolvedValue(txn());
    render(<Review meta={meta} openTxn={() => {}} />);
    fireEvent.change(await screen.findByLabelText("Family member"), { target: { value: "2" } });
    expect(api.updateTransaction).not.toHaveBeenCalled();
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Gift you received" })); });
    expect(api.updateTransaction).toHaveBeenCalledWith("k1", { txn_type: "family", person_id: 2, purpose: "gift_received" });
  });
});
