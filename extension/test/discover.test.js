import { describe, expect, it } from "vitest";
import { commonPolicyUrls, rankLinks, siteSignals } from "../lib/discover.js";

const home = [
  { href: "/shop", text: "Shop" },
  { href: "/about", text: "About us" },
  { href: "/cookies", text: "Cookie settings" },
  { href: "/terms-of-use", text: "Terms of Use", footer: true },
  { href: "/legal/privacy-policy", text: "Privacy Policy", footer: true },
  { href: "/grievance", text: "Grievance Officer", footer: true },
  { href: "/contact", text: "Contact us", footer: true },
  { href: "/hi/", text: "हिन्दी", footer: true },
  { href: "/optout", text: "Do Not Sell or Share My Personal Information", footer: true },
];
const base = "https://acme.example/";

describe("rankLinks", () => {
  const links = rankLinks(home, base);
  it("finds the policy in the footer and ignores cookie settings", () => {
    expect(links.policy[0].url).toBe("https://acme.example/legal/privacy-policy");
    expect(links.policy[0].reasons).toContain("footer");
    expect(links.policy.every((l) => !l.url.includes("cookies"))).toBe(true);
  });
  it("finds grievance, contact and terms links", () => {
    expect(links.contact[0].url).toMatch(/grievance$/);
    expect(links.terms[0].url).toMatch(/terms-of-use$/);
  });
  it("reads Hindi anchor text", () => {
    const l = rankLinks([{ href: "/p1", text: "गोपनीयता नीति" }, { href: "/s1", text: "शिकायत" }], "https://example.in/");
    expect(l.policy[0].url).toBe("https://example.in/p1");
    expect(l.contact[0].url).toBe("https://example.in/s1");
  });
  it("accepts a URL pattern alone and skips mailto and fragments", () => {
    expect(rankLinks([{ href: "/privacy", text: "Our approach" }], "https://x.in/").policy[0].reasons[0]).toBe("URL pattern");
    const none = rankLinks([{ href: "mailto:p@x.in", text: "Privacy Policy" }, { href: "#privacy", text: "Privacy Policy" }], "https://x.in/");
    expect(none.policy).toEqual([]);
  });
});

describe("siteSignals", () => {
  it("collects the site-level checks", () => {
    const links = rankLinks(home, base);
    const sig = siteSignals(home, links, base, ["hi-IN", "en-IN"], "en");
    expect(sig.policy_link).toMatch(/privacy-policy$/);
    expect(sig.grievance_link).toMatch(/grievance$/);
    expect(sig.indian_language_hreflang).toEqual(["hi"]);
    expect(sig.indian_language_switchers).toContain("हिन्दी");
    expect(sig.do_not_sell_link).toBe("https://acme.example/optout");
  });
  it("is empty on an empty page", () => {
    const sig = siteSignals([], rankLinks([], base), base);
    expect(sig.policy_link).toBeNull();
    expect(sig.do_not_sell_link).toBeNull();
  });
});

describe("commonPolicyUrls", () => {
  it("builds root-relative guesses", () => {
    expect(commonPolicyUrls("https://x.in/a/b")[0]).toBe("https://x.in/privacy-policy");
  });
});
