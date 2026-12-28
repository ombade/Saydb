// Runs before the page is drawn, so a person who chose light never sees a dark flash. It is a
// file rather than an inline script because the content security policy refuses inline ones.
// Keep the key and values in step with src/theme/theme.ts.
try {
  document.documentElement.dataset.theme =
    localStorage.getItem("dbsay-theme") === "light" ? "light" : "dark";
} catch {
  document.documentElement.dataset.theme = "dark";
}
