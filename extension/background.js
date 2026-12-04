import { rankLinks, siteSignals, commonPolicyUrls } from "./lib/discover.js";

const key = (tabId) => `scan:${tabId}`;

async function scanTab(tab) {
  let state;
  try {
    const [{ result }] = await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ["content.js"] });
    const links = rankLinks(result.anchors, result.pageUrl);
    state = {
      tabId: tab.id,
      pageUrl: result.pageUrl,
      links,
      signals: siteSignals(result.anchors, links, result.pageUrl, result.hreflangs, result.htmlLang),
      fallbackUrls: commonPolicyUrls(result.pageUrl),
    };
  } catch (err) {
    state = { tabId: tab.id, pageUrl: tab.url ?? "", error: `This page cannot be scanned: ${err.message}` };
  }
  await chrome.storage.session.set({ [key(tab.id)]: state });
  return state;
}

chrome.action.onClicked.addListener(async (tab) => {
  await chrome.sidePanel.open({ tabId: tab.id });
  await scanTab(tab);
});

// The panel asks for the policy page; this is where the fetch happens.
async function fetchPolicy(url) {
  try {
    const res = await fetch(url, { credentials: "omit", redirect: "follow" });
    if (!res.ok) return { ok: false, reason: `HTTP ${res.status}` };
    const type = (res.headers.get("content-type") || "").split(";")[0].trim().toLowerCase();
    if (type && !["text/html", "application/xhtml+xml", "text/plain"].includes(type)) {
      return { ok: false, reason: `unsupported content type ${type}` };
    }
    return { ok: true, html: await res.text(), finalUrl: res.url };
  } catch (err) {
    // Without host access a cross-origin fetch fails; the panel then asks the user for permission.
    return { ok: false, needsPermission: true, reason: String(err.message || err) };
  }
}

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg?.type === "fetch-policy") {
    fetchPolicy(msg.url).then(sendResponse);
    return true;
  }
  if (msg?.type === "rescan") {
    chrome.tabs.get(msg.tabId).then(scanTab).then(sendResponse);
    return true;
  }
  return false;
});
