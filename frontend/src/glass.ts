/* Small behaviours behind the frosted-glass look (see the GLASS section of skins.css).
   Nothing here is needed to use the app: without it the CSS still renders, just without
   the "selected section" highlight and the scrolled-bar state. */

const SECTION = ".card";

/** Wires the document once; returns a function that undoes it. */
export function installGlass(): () => void {
  const root = document.documentElement;
  let selected: Element | null = null;

  // The bar gets a stronger frost once content has started to slide under it.
  const onScroll = () => {
    if (window.scrollY > 4) root.setAttribute("data-scrolled", "");
    else root.removeAttribute("data-scrolled");
    // How far down the page you are, for the hairline under the bar.
    const room = root.scrollHeight - window.innerHeight;
    root.style.setProperty("--scroll", room > 0 ? String(Math.min(1, window.scrollY / room)) : "0");
  };

  // Clicking inside a section selects it; clicking anywhere else clears the selection.
  const onDown = (e: PointerEvent) => {
    const target = e.target;
    const next = target instanceof Element ? target.closest(SECTION) : null;
    // A nested card belongs to the section around it.
    const section = next?.parentElement?.closest(SECTION) ?? next;
    if (section === selected) return;
    selected?.classList.remove("is-selected");
    selected = section;
    selected?.classList.add("is-selected");
  };

  const onKey = (e: KeyboardEvent) => {
    if (e.key !== "Escape" || !selected) return;
    selected.classList.remove("is-selected");
    selected = null;
  };

  onScroll();
  window.addEventListener("scroll", onScroll, { passive: true });
  document.addEventListener("pointerdown", onDown, { passive: true });
  document.addEventListener("keydown", onKey);
  return () => {
    window.removeEventListener("scroll", onScroll);
    document.removeEventListener("pointerdown", onDown);
    document.removeEventListener("keydown", onKey);
    root.removeAttribute("data-scrolled");
    root.style.removeProperty("--scroll");
    selected?.classList.remove("is-selected");
  };
}
