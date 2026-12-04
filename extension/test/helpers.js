import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
export const fixture = (name) => readFileSync(join(here, "../../tests/fixtures", name), "utf8");
export const checklist = JSON.parse(readFileSync(join(here, "../lib/dpdp.json"), "utf8"));
