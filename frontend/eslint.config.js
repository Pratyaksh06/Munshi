// Lint rules that `tsc` cannot give: hooks mistakes, unsafe patterns, loose equality.
//
// `typescript-eslint` is not used: it needs the TypeScript JavaScript API, which TypeScript 7 (the
// native compiler this project builds with) does not ship. Babel parses the TypeScript syntax
// instead. Type errors, unused variables and undefined names are `tsc`'s job (see tsconfig.json),
// so the matching ESLint rules are off here.
import js from "@eslint/js";
import babelParser from "@babel/eslint-parser";
import reactHooks from "eslint-plugin-react-hooks";
import globals from "globals";

export default [
  { ignores: ["dist/**", "node_modules/**", "coverage/**"] },
  js.configs.recommended,
  {
    // Plain script served as-is (see index.html); not a module.
    files: ["public/*.js"],
    languageOptions: { sourceType: "script", globals: { ...globals.browser } },
    rules: { "no-unused-vars": ["error", { caughtErrors: "none" }] },
  },
  {
    files: ["src/**/*.{ts,tsx}", "*.ts"],
    languageOptions: {
      parser: babelParser,
      parserOptions: {
        requireConfigFile: false,
        babelOptions: { presets: [["@babel/preset-react", { runtime: "automatic" }], "@babel/preset-typescript"] },
      },
      globals: { ...globals.browser, ...globals.es2022 },
    },
    plugins: { "react-hooks": reactHooks },
    rules: {
      // The long-standing hook rules are errors. The newer React Compiler hints below flag the
      // app's load-data-in-an-effect pattern; they are warnings, and CI fails if their number
      // grows (`npm run lint` uses --max-warnings).
      "react-hooks/rules-of-hooks": "error",
      "react-hooks/exhaustive-deps": "error",
      "react-hooks/set-state-in-effect": "warn",
      "react-hooks/purity": "warn",
      "react-hooks/immutability": "warn",
      "no-undef": "off",
      "no-unused-vars": "off",
      "no-redeclare": "off",
      eqeqeq: ["error", "always", { null: "ignore" }],
      "no-var": "error",
      "prefer-const": "error",
      "no-eval": "error",
      "no-implied-eval": "error",
      "no-new-func": "error",
      "no-throw-literal": "error",
      "no-console": ["error", { allow: ["warn", "error"] }],
      "no-restricted-syntax": [
        "error",
        { selector: "JSXAttribute[name.name='dangerouslySetInnerHTML']", message: "Never inject HTML: the page is the only thing between your data and a script." },
      ],
    },
  },
];
