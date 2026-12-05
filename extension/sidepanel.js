import { analyseHtml } from "./lib/analyse.js";
import { COMMON_PATHS } from "./lib/discover.js";

// Below this size the page is almost certainly a JavaScript shell or a stub, not the policy.
const MIN_POLICY_CHARS = 1000;
const $ = (id) => document.getElementById(id);
const SHOWN = { present: "Present", partial: "Partial", absent: "Absent", unknown: "Unknown" };
let checklist;
let tabId;
let scan;

async function loadChecklist() {
  checklist ??= await (await fetch(chrome.runtime.getURL("lib/dpdp.json"))).json();
  return checklist;
}

function el(tag, props = {}, ...kids) {
  const node = Object.assign(document.createElement(tag), props);
  kids.forEach((k) => node.append(k));
  return node;
}

function setStatus(text) {
  $("status").textContent = text;
}

const TYPE_NOTE = {
  conduct: "A duty about conduct, not a disclosure: an absent label is not a shortfall.",
  indicator: "An indicator: no duty to say this, so absent is not a shortfall.",
  form: "About the form of the notice; this check cannot judge it.",
  measure: "Measured, not labelled present or absent; this check cannot judge it.",
};

function refLine(it) {
  const parts = [it.source ? `DPDP ${it.source}` : "No DPDP source"];
  if (it.commencement) parts.push(`in force from ${it.commencement}`);
  if (TYPE_NOTE[it.duty_type]) parts.push(TYPE_NOTE[it.duty_type]);
  return parts.join(" · ");
}

function renderReport(report, signals) {
  const root = $("panel-dpdp");
  root.replaceChildren();
  root.append(
    el("p", { className: "muted" }, `${report.url} · ${report.language}, ${report.characters} characters · method ${report.method}, checklist ${report.checklist_version}`),
  );
  for (const it of report.items) {
    const card = el("div", { className: "item" });
    card.append(
      el("h3", {}, el("span", { className: `badge ${it.value}` }, SHOWN[it.value]), `${it.item_id} ${it.duty}`),
      el("div", { className: "ref" }, refLine(it)),
    );
    for (const ev of it.evidence.slice(0, 2)) {
      card.append(
        el("blockquote", {}, el("span", { className: "where" }, ev.heading_path.join(" › ") || "(no heading)"), ev.text),
      );
    }
    root.append(card);
  }
  if (signals) {
    const list = el("dl", { className: "signals" });
    const rows = [
      ["Policy link", signals.policy_link],
      ["Grievance link", signals.grievance_link],
      ["Indian-language option", [...signals.indian_language_hreflang, ...signals.indian_language_switchers].join(", ")],
      ["Do Not Sell or Share link", signals.do_not_sell_link],
    ];
    for (const [k, v] of rows) list.append(el("dt", {}, k), el("dd", {}, v || "not seen"));
    root.append(el("h2", {}, "Site signals"), list);
  }
}

function fetchViaWorker(url) {
  return chrome.runtime.sendMessage({ type: "fetch-policy", url });
}

async function candidateUrls() {
  const policy = scan?.links?.policy ?? [];
  const urls = policy.map((l) => l.url);
  if (!urls.length && scan?.pageUrl) {
    const root = new URL(scan.pageUrl).origin;
    urls.push(...COMMON_PATHS.map((p) => root + p));
  }
  return urls;
}

async function runCheck() {
  $("check").disabled = true;
  try {
    const urls = await candidateUrls();
    if (!urls.length) return setStatus("No privacy policy link found on this page.");
    const cl = await loadChecklist();
    for (const url of urls.slice(0, 6)) {
      setStatus(`Fetching ${url} ...`);
      let res = await fetchViaWorker(url);
      if (!res.ok && res.needsPermission) {
        const origin = `${new URL(url).origin}/*`;
        // Runs inside the click handler, so the browser accepts the permission request.
        const granted = await chrome.permissions.request({ origins: [origin] });
        if (!granted) return setStatus(`Permission for ${new URL(url).origin} was not granted, so the policy was not fetched.`);
        res = await fetchViaWorker(url);
      }
      if (!res.ok) {
        setStatus(`Could not read ${url}: ${res.reason}`);
        continue;
      }
      const report = analyseHtml(res.html, cl, res.finalUrl || url);
      if (report.characters < MIN_POLICY_CHARS) {
        setStatus(`${url} gave only ${report.characters} characters, too little to check. It may need JavaScript, which this check does not run.`);
        continue;
      }
      renderReport(report, scan.signals);
      return setStatus(`Checked ${report.segments} sentences. Method M0 (phrase lists).`);
    }
  } finally {
    $("check").disabled = false;
  }
}

function showScan() {
  $("check").disabled = !scan || Boolean(scan.error);
  if (!scan) return;
  $("site").textContent = scan.error ?? new URL(scan.pageUrl).host;
  if (scan.error) return setStatus("");
  const best = scan.links.policy[0];
  setStatus(best ? `Policy link found: ${best.url}` : "No policy link found; common paths will be tried.");
}

async function init() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  tabId = tab?.id;
  if (tabId === undefined) return;
  $("panel-dpdp").replaceChildren();
  const stored = await chrome.storage.session.get(`scan:${tabId}`);
  scan = stored[`scan:${tabId}`];
  if (scan) showScan();
  else {
    $("check").disabled = true;
    $("site").textContent = "Click the toolbar button on this tab to start.";
    setStatus("");
  }
}

chrome.tabs.onActivated.addListener(() => init());

chrome.storage.onChanged.addListener((changes) => {
  if (tabId !== undefined && changes[`scan:${tabId}`]) {
    scan = changes[`scan:${tabId}`].newValue;
    showScan();
  }
});

for (const tab of document.querySelectorAll("[role=tab]")) {
  tab.addEventListener("click", () => {
    for (const t of document.querySelectorAll("[role=tab]")) {
      const on = t === tab;
      t.setAttribute("aria-selected", String(on));
      $(t.getAttribute("aria-controls")).hidden = !on;
    }
  });
}
$("check").addEventListener("click", runCheck);
init();
