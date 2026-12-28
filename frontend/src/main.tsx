import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
// Ubuntu: 300 for large figures, 400/500/700 for text. Each file covers all subsets by
// unicode-range, so the browser fetches only what a page uses (₹ lives outside basic Latin).
import "@fontsource/ubuntu/300.css";
import "@fontsource/ubuntu/400.css";
import "@fontsource/ubuntu/500.css";
import "@fontsource/ubuntu/700.css";
import "@fontsource/ubuntu-mono/400.css";
// Instrument Serif: titles and money figures (roman and italic; ₹ is in its latin-ext file).
import "@fontsource/instrument-serif/400.css";
import "@fontsource/instrument-serif/400-italic.css";
import "./styles.css";
import "./skins.css";

const root = document.getElementById("root");
if (!root) throw new Error("missing #root element");

createRoot(root).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
