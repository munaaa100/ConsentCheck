// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import { analyseHtml, DISCLAIMER } from "../lib/analyse.js";
import { labelItem } from "../lib/aggregate.js";
import { segment } from "../lib/segment.js";
import { checklist, fixture } from "./helpers.js";

const item = (id) => checklist.items.find((i) => i.id === id);
const values = (name) =>
  Object.fromEntries(analyseHtml(fixture(name), checklist, "https://acme.example/p").items.map((i) => [i.item_id, i.value]));

describe("analyseHtml on the invented fixtures (same labels as the Python tests)", () => {
  it("English policy", () => {
    const v = values("policy.html");
    for (const id of ["D01", "D02", "D04", "D05", "D07", "D09", "D10", "D12"]) expect(v[id], id).toBe("present");
    expect(v.D11).toBe("partial");
    for (const id of ["D06", "D08", "D13"]) expect(v[id], id).toBe("absent");
  });
  it("sparse policy: a weak contact hint and the language only", () => {
    const v = values("policy_sparse.html");
    expect(Object.entries(v).filter(([, x]) => x !== "absent")).toEqual([["D09", "partial"], ["D10", "present"]]);
  });
  it("Hindi policy", () => {
    const v = values("policy_hi.html");
    expect([v.D05, v.D07, v.D10]).toEqual(["present", "present", "present"]);
  });
  it("carries evidence, the disclaimer and the checklist version", () => {
    const r = analyseHtml(fixture("policy.html"), checklist, "https://acme.example/p");
    const d07 = r.items.find((i) => i.item_id === "D07");
    expect(d07.evidence.some((e) => e.text.includes("within 30 days"))).toBe(true);
    expect(d07.evidence[0].heading_path.length).toBeGreaterThan(0);
    expect(r.disclaimer).toBe(DISCLAIMER);
    expect(DISCLAIMER).toBe("Checks what the text says. Not legal advice.");
    expect(r.checklist_version).toMatch(/unverified/);
  });
});

describe("labelItem windows", () => {
  const doc = { doc_id: "d", language: "en" };
  it("second group must be near the anchor", () => {
    const filler = Array.from({ length: 10 }, (_, n) => `Sentence number ${n} is only filler text here.`).join(" ");
    const far = segment("d", `You may withdraw your consent whenever you like. ${filler} Email us at help@a.example.`, []);
    expect(labelItem(item("D04"), doc, far).value).toBe("partial");
    const near = segment("d", "You may withdraw your consent whenever you like. Email us at help@a.example.", []);
    expect(labelItem(item("D04"), doc, near).value).toBe("present");
  });
  it("language items look at the document language", () => {
    expect(labelItem(item("D10"), { doc_id: "d", language: "und" }, []).value).toBe("absent");
    expect(labelItem(item("D10"), { doc_id: "d", language: "hi" }, []).value).toBe("present");
  });
});
