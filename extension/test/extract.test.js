// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import { detectLanguage, extractFromDocument } from "../lib/extract.js";
import { segment } from "../lib/segment.js";
import { fixture } from "./helpers.js";

const parse = (name) => new DOMParser().parseFromString(fixture(name), "text/html");

describe("extractFromDocument", () => {
  it("keeps main text and headings, drops navigation and footer", () => {
    const ext = extractFromDocument(parse("policy.html"));
    expect(ext.text).toContain("We collect your name");
    expect(ext.text).not.toContain("Terms");
    const heads = ext.headings.map(([s, e]) => ext.text.slice(s, e));
    expect(heads).toContain("Information we collect");
    expect(ext.language).toBe("en");
    expect(ext.title).toMatch(/^Privacy Policy/);
  });
  it("round-trips: segment offsets match the extracted text", () => {
    const ext = extractFromDocument(parse("policy_hi.html"));
    expect(ext.language).toBe("hi");
    for (const s of segment("d", ext.text, ext.headings)) expect(ext.text.slice(s.start, s.end)).toBe(s.text);
  });
});

describe("detectLanguage", () => {
  it("returns und for empty or odd text", () => {
    expect(detectLanguage("")).toBe("und");
    expect(detectLanguage("12345 67890")).toBe("und");
    expect(detectLanguage("Zxqv wvut")).toBe("und");
  });
});
