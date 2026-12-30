// Runs before the page is drawn, so the wrong theme never flashes.
const saved = localStorage.getItem("theme");
document.documentElement.dataset.theme =
  saved || (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark");
