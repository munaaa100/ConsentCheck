import { describe, expect, it } from "vitest";
import { normalise, matchGroup } from "../lib/rules.js";
import { segment } from "../lib/segment.js";
import { checklist } from "./helpers.js";

const item = (id) => checklist.items.find((i) => i.id === id);

describe("normalise", () => {
  it("lower-cases, straightens quotes and collapses space", () => {
    expect(normalise("It’s  A—B")).toBe("it's a-b");
  });
});

describe("matchGroup", () => {
  it("respects word boundaries", () => {
    const segs = (t) => segment("d", t, []);
    const g = item("D06").groups[0];
    expect(matchGroup(g, segs("The nominee list is public."))).toEqual([0]);
    expect(matchGroup(g, segs("Denominee is not a word we use."))).toEqual([]);
  });
  it("matches Hindi substrings and regex phrases", () => {
    const g = item("D07").groups[1];
    expect(matchGroup(g, segment("d", "हम 30 दिनों के भीतर उत्तर देंगे।", []))).toEqual([0]);
    expect(matchGroup(g, segment("d", "We reply within thirty days.", []))).toEqual([0]);
    expect(matchGroup(g, segment("d", "We reply soon.", []))).toEqual([]);
  });
  it("matches email addresses for contact items", () => {
    const g = item("D09").groups[1];
    expect(matchGroup(g, segment("d", "Write to dpo@acme.example today.", []))).toEqual([0]);
  });
});
