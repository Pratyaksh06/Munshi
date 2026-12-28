// Settings > Diagnostics.
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Diagnostics } from "../api";

vi.mock("../api", async (importOriginal) => {
  const real = await importOriginal<typeof import("../api")>();
  return { ...real, api: { ...real.api, diagnostics: vi.fn() } };
});

const { api } = await import("../api");
const { DiagnosticsCard, diagnosticsText, formatBytes } = await import("../diagnostics");

const sample: Diagnostics = {
  version: "0.1.0", python: "3.12.4", platform: "win32", uptime_seconds: 7200, data_dir: "~\\AppData\\Local\\munshi",
  bind_address: "127.0.0.1:8787", schema_revision: "f7b2d4e8a913", schema_up_to_date: true, database_bytes: 5_242_880,
  backups: { count: 14, latest_at: "2026-12-21T02:00:00+00:00", folder_bytes: 73_400_320 },
  counts: { artifacts: 320, observations: 410, transactions: 165, statements: 3 },
  sources: { email: 2, sms: 3, statements: 1, problems: 0 },
  jobs: { sync: { at: "2026-12-22T08:00:00+00:00", status: "ok", trigger: "schedule", error: null }, maintenance: null },
  preferences: { currency: "INR", currencies: ["INR", "USD"], timezone: "Asia/Kolkata" },
  last_start_error: null,
};

beforeEach(() => { (api.diagnostics as unknown as ReturnType<typeof vi.fn>).mockResolvedValue(sample); });
afterEach(cleanup);

describe("diagnostics", () => {
  it("formats sizes", () => {
    expect(formatBytes(null)).toBe("—");
    expect(formatBytes(900)).toBe("900 B");
    expect(formatBytes(5_242_880)).toBe("5.0 MB");
    expect(formatBytes(73_400_320)).toBe("70 MB");
  });

  it("writes a plain-text report that can be pasted", () => {
    const text = diagnosticsText(sample);
    expect(text).toContain("Munshi 0.1.0 on win32, Python 3.12.4, up 2 h");
    expect(text).toContain("165 transactions");
    expect(text).toContain("Last maintenance: Never");
    expect(text).toContain("Last start error: none");
  });

  it("shows the facts, and a start error when there is one", async () => {
    (api.diagnostics as unknown as ReturnType<typeof vi.fn>).mockResolvedValue({ ...sample, last_start_error: "port 8787 is in use" });
    render(<DiagnosticsCard />);
    expect(await screen.findByText("port 8787 is in use")).toBeTruthy();
    expect(screen.getByText(/165 transactions/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Copy" })).toBeTruthy();
  });
});
