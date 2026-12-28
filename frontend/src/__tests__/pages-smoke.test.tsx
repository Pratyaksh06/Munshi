// Every page opens: a guard that a refactor of the page modules did not break one of them.
// The server never answers here, so each page shows its loading state, which still runs its hooks
// and the whole first render.
import { cleanup, render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ReactElement } from "react";
import type { Meta, Preferences } from "../api";

vi.mock("../api", async (importOriginal) => {
  const real = await importOriginal<typeof import("../api")>();
  const never = () => new Promise<never>(() => {});
  return { ...real, api: new Proxy({}, { get: () => never }) };
});

const { Overview } = await import("../features/overview");
const { Family } = await import("../features/family");
const { Reports } = await import("../features/reports");
const { SourcesPage } = await import("../features/sources");
const { SettingsPage } = await import("../features/settings");

const meta: Meta = {
  txn_types: { expense: "Expense" }, expense_categories: [], income_categories: [], investment_categories: [],
  spend_groups: [], family_purposes: {}, loan_purposes: {}, people: [], accounts: [], today: "2026-10-15",
};
const prefs: Preferences = {
  currency: "INR", currencies: ["INR"], timezone: "Asia/Kolkata", amounts: {},
  effective_amounts: { INR: { review: 5000, salary_min: 25000 } }, in_use: [], supported: [{ code: "INR", exponent: 2 }],
};
const nav = () => {};

// jsdom has no CSS.escape, which the segmented control uses to find its buttons.
if (!globalThis.CSS?.escape) Object.assign(globalThis, { CSS: { escape: (value: string) => value } });

afterEach(cleanup);

describe("pages", () => {
  const pages: [string, () => ReactElement][] = [
    ["Overview", () => <Overview meta={meta} nav={nav} />],
    ["Family", () => <Family meta={meta} nav={nav} openTxn={() => {}} />],
    ["Reports", () => <Reports meta={meta} />],
    ["Sources", () => <SourcesPage />],
    ["Settings", () => <SettingsPage meta={meta} openTxn={() => {}} prefs={prefs} onPrefs={() => {}} />],
  ];
  it.each(pages)("%s renders", (_name, page) => {
    const { container } = render(page());
    expect(container.innerHTML.length).toBeGreaterThan(50);
  });
});
