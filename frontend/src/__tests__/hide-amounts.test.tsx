import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { areAmountsHidden, money, moneyShort, setAmountsHidden, setCurrency, setLocale } from "../format";

describe("hide amounts switch", () => {
  afterEach(() => setAmountsHidden(false));

  it("formats normally while shown", () => {
    expect(areAmountsHidden()).toBe(false);
    expect(money(12345678)).toBe("₹1,23,456.78");
    expect(moneyShort(12345678)).toBe("₹1.2L");
  });

  it("masks every rupee figure while hidden, whatever the sign or options", () => {
    setAmountsHidden(true);
    expect(areAmountsHidden()).toBe(true);
    for (const text of [money(12345678), money(-500, { whole: true }), money(500, { sign: true }), moneyShort(9_99_99_999), moneyShort(-5)]) {
      expect(text).toBe("₹ ••••");
      expect(text).not.toMatch(/\d/);
    }
  });

  it("remembers the choice for this tab", () => {
    setAmountsHidden(true);
    expect(sessionStorage.getItem("munshi-hide-amounts")).toBe("1");
    setAmountsHidden(false);
    expect(sessionStorage.getItem("munshi-hide-amounts")).toBe("0");
  });
});

describe("other currencies", () => {
  beforeEach(() => setLocale("en-US"));
  afterEach(() => { setCurrency("INR"); setAmountsHidden(false); setLocale(undefined); });

  it("formats in the chosen currency, with its own minor units", () => {
    setCurrency("USD");
    expect(money(123456)).toBe("$1,234.56");
    expect(money(123456, { whole: true })).toBe("$1,235");
    expect(money(-500, { sign: true })).toBe("−$5.00");
    expect(moneyShort(123456789)).toMatch(/^\$1\.2M$/);
    expect(moneyShort(95000)).toBe("$950");
    setCurrency("JPY");
    expect(money(1200)).toBe("¥1,200");
  });

  it("masks with the current currency's symbol", () => {
    setCurrency("EUR");
    setAmountsHidden(true);
    expect(money(100)).toBe("€ ••••");
  });
});
