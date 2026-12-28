// The transactions list starts with 15 rows and offers "Show 15 more" and "Show all".
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Meta, Txn } from "../api";

vi.mock("../api", async (importOriginal) => {
  const real = await importOriginal<typeof import("../api")>();
  return { ...real, api: { ...real.api, transactions: vi.fn() } };
});

const { api } = await import("../api");
const { Transactions } = await import("../features/transactions");

const meta: Meta = {
  txn_types: { expense: "Expense" }, expense_categories: ["Groceries"], income_categories: [], investment_categories: [],
  spend_groups: [], family_purposes: {}, loan_purposes: {}, people: [], accounts: [], today: "2026-10-15",
};

const TOTAL = 50;
const all: Txn[] = Array.from({ length: TOTAL }, (_, i) => ({
  key: `k${i}`, date: `2026-10-${String(28 - (i % 28)).padStart(2, "0")}T10:00:00+05:30`, time_known: true, direction: "debit",
  amount: 10_000 + i, currency: "INR", rail: "upi", reference: null, counterparty: `Shop ${i}`, status: "posted",
  txn_type: "expense", category: "Groceries", purpose: null, person_id: null, person: null, account: null,
  needs_review: false, review_reason: null, knowledge: "known", note: null, linked_key: null,
} as unknown as Txn));

const mocked = <T,>(fn: T) => fn as unknown as ReturnType<typeof vi.fn>;
const rows = () => document.querySelectorAll(".txn-row").length;

beforeEach(() => {
  vi.clearAllMocks();
  mocked(api.transactions).mockImplementation(async (p: { limit?: number; offset?: number }) => {
    const off = p.offset ?? 0;
    return { total: TOTAL, items: all.slice(off, off + (p.limit ?? 200)) };
  });
});
afterEach(cleanup);

describe("transactions paging", () => {
  it("starts with 15 rows", async () => {
    render(<Transactions meta={meta} params={{}} openTxn={() => {}} />);
    await screen.findByText(/Showing 15 of 50/);
    expect(rows()).toBe(15);
    expect(mocked(api.transactions).mock.calls[0]?.[0]).toMatchObject({ limit: 15 });
  });

  it("adds 15 more at a time", async () => {
    render(<Transactions meta={meta} params={{}} openTxn={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "Show 15 more" }));
    await waitFor(() => expect(rows()).toBe(30));
  });

  it("shows everything at once, and can go back to 15", async () => {
    render(<Transactions meta={meta} params={{}} openTxn={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "Show all 50" }));
    await waitFor(() => expect(rows()).toBe(50));
    expect(screen.queryByRole("button", { name: /Show all/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Show first 15" }));
    await waitFor(() => expect(rows()).toBe(15));
  });
});
