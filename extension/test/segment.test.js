import { describe, expect, it } from "vitest";
import { segment, splitSentences } from "../lib/segment.js";

describe("splitSentences", () => {
  it("does not split on abbreviations", () => {
    const text = "Acme Pvt. Ltd. is in Delhi, e.g. near the fort. It has an office. Second one!";
    expect(splitSentences(text).map(([s, e]) => text.slice(s, e))).toEqual([
      "Acme Pvt. Ltd. is in Delhi, e.g. near the fort.",
      "It has an office.",
      "Second one!",
    ]);
  });
  it("splits on the Hindi danda", () => {
    const text = "यह पहला वाक्य है। यह दूसरा वाक्य है।";
    expect(splitSentences(text).map(([s, e]) => text.slice(s, e))).toEqual(["यह पहला वाक्य है।", "यह दूसरा वाक्य है।"]);
  });
});

describe("segment", () => {
  const text = "Privacy Policy\nWe collect data. We use it.\nYour rights\nYou can ask for a copy.";
  const headings = [[0, 14, 1], [43, 54, 2]];
  it("offsets match the text exactly", () => {
    for (const s of segment("d", text, headings)) expect(text.slice(s.start, s.end)).toBe(s.text);
  });
  it("carries the heading path", () => {
    const segs = segment("d", text, headings);
    expect(segs.map((s) => s.heading_path)).toEqual([
      ["Privacy Policy"], ["Privacy Policy"], ["Privacy Policy", "Your rights"],
    ]);
  });
  it("infers headings when none are given", () => {
    const segs = segment("d", "Your rights\nYou can ask for a copy of your data. You can ask us to correct it.");
    expect(segs.map((s) => s.heading_path)).toEqual([["Your rights"], ["Your rights"]]);
  });
});
