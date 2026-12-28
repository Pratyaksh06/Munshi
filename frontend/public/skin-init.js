// Sets the saved light/dark theme before the first paint so the page doesn't flash the default one.
try {
  var theme = localStorage.getItem("munshi-theme");
  if (!theme) theme = matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  document.documentElement.dataset.theme = theme;
} catch (e) {
  /* storage blocked: the defaults stand */
}
