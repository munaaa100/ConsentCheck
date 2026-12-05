import { existsSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { checklist } from "./helpers.js";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const manifest = JSON.parse(readFileSync(join(root, "manifest.json"), "utf8"));

describe("manifest", () => {
  it("is Manifest V3 and every referenced file exists", () => {
    expect(manifest.manifest_version).toBe(3);
    for (const f of [manifest.background.service_worker, manifest.side_panel.default_path, "content.js"]) {
      expect(existsSync(join(root, f)), f).toBe(true);
    }
  });
  it("asks for no host access up front and no network-wide permissions", () => {
    expect(manifest.host_permissions).toBeUndefined();
    expect(manifest.content_scripts).toBeUndefined();
    expect(manifest.permissions).toEqual(expect.arrayContaining(["activeTab"]));
    expect(manifest.permissions).not.toContain("tabs");
    expect(manifest.optional_host_permissions.length).toBeGreaterThan(0);
  });
  it("ships the checklist exported from the Python side", () => {
    expect(checklist.items.map((i) => i.id)).toHaveLength(21);
    expect(checklist.items.map((i) => i.id)).toEqual(
      expect.arrayContaining(["D01", "D16", "F1", "F2", "X1", "X2", "X3"]),
    );
    expect(checklist.version).toBe("v1");
    expect(checklist.status).toMatch(/^verified/);
  });
});
