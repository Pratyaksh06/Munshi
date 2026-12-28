/** How the app speaks: its own line under every page title, and its own "please wait". */
export interface Voice {
  hints: Record<string, string>;
  wait: string;
  /** How long figures take to count up. */
  countMs: number;
}

// A clerk. Short, exact, no ornament.
const VOICE: Voice = {
  hints: {
    overview: "Income, spending, what is left.", spending: "Spending by group and merchant.",
    transactions: "Every payment.", review: "Needs your answer.",
    family: "Family transfers and loans.", trail: "Where family transfers went.",
    assets: "Assets, debts, net.", reports: "Monthly figures and exports.",
    statements: "Uploaded statements, checked.", sources: "Sources, sync, backups.",
    settings: "People, rules, password.",
  },
  wait: "Working…",
  countMs: 450,
};

export const useVoice = (): Voice => VOICE;
