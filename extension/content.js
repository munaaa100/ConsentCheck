// Injected into the active tab when the user clicks the toolbar button (activeTab).
// Collects links and language hints; ranking happens in lib/discover.js.
(() => {
  const anchors = [...document.querySelectorAll("a[href]")].map((a) => ({
    href: a.getAttribute("href"),
    text: a.textContent || a.getAttribute("title") || a.getAttribute("aria-label") || "",
    footer: Boolean(a.closest("footer")),
  }));
  const hreflangs = [...document.querySelectorAll("link[rel~='alternate'][hreflang]")].map((l) =>
    l.getAttribute("hreflang"),
  );
  return {
    pageUrl: location.href,
    anchors,
    hreflangs,
    htmlLang: document.documentElement.lang || "",
  };
})();
