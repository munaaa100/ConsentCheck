# ConsentCheck

ConsentCheck checks what a website's privacy policy and notices tell you, against India's Digital Personal Data Protection Act, 2023 and the DPDP Rules, 2025. It also shows the matching disclosures under the EU's GDPR and California's CCPA.

> ConsentCheck reports what a text discloses. It is not legal advice, and it does not decide whether anyone complies with a law.

## Status

Early development. A first skeleton runs end to end with a rules baseline (M0) and checklist v1 (21 DPDP items, with GDPR and CCPA items and a crosswalk; checked against the law texts, legal review pending). The checklist, data and trained models are still being built, so treat every result as a demonstration of the pipeline, not a finding about any site.

## What it will do

- Find a site's privacy policy, notices and contact pages.
- Check them against a checklist of DPDP duties, each tied to its section or rule, and show the sentence behind every answer.
- Show the matching GDPR and CCPA items side by side.
- Run on your own device. The browser extension uses a small model that runs inside the browser, so page text never leaves your computer.

## Try it

Needs [uv](https://docs.astral.sh/uv/). The package uses Python 3.12.

```bash
uv python install 3.12
uv venv --python 3.12 .venv
uv pip install -e ".[dev]"
.venv/bin/consentcheck check example.in      # prints a table, writes out/example.in.json
.venv/bin/pytest
```

The command fetches politely: it reads `robots.txt`, makes at most one request per second to a site, identifies itself as `consentcheck-research/0.1`, and reports a site as blocked instead of working around bot protection. Pages that need JavaScript to show their text are read only with the crawler's `--render` option (below).

### Sampling frame and crawler

```bash
uv pip install -e ".[dev,render]"            # render is optional: headless Chrome for script-built pages
.venv/bin/consentcheck sample build -o frame.csv          # Tranco .in domains, NIFTY-500 sites, Google Play India
.venv/bin/consentcheck sample pilot --frame frame.csv -o pilot.csv
.venv/bin/consentcheck crawl --frame pilot.csv --manifest manifest.csv --data data/snapshots --render
```

The frame lists Indian country domains from the Tranco list (government, education and general strata), the websites of NIFTY-500 companies, and the developer sites of top free apps on Google Play India, each with a sector and the rule that gave it. The crawler finds the policy, notice and grievance pages of each site, stores their text and raw page under `data/` (not in git) and appends one row per document to a manifest: domain, URL, kind, fetch time, status, SHA-256 of the text and language. A site that refuses us is logged as `blocked` and left alone; robots.txt is read first and obeyed, and no site gets more than one request per second.

### Browser extension

```bash
cd extension
npm ci
npm test
```

Then open `chrome://extensions`, turn on Developer mode, choose "Load unpacked" and select the `extension/` folder. Open a site, click the ConsentCheck button, then "Check this site's privacy policy". The panel has an India (DPDP) tab; the EU and California tabs are placeholders. The extension asks for `activeTab` and, only when the policy lives on another origin, for access to that origin at the moment you click. It sends nothing anywhere.

After changing the files in `src/consentcheck/checklist/`, run `consentcheck export-checklist` to refresh `extension/lib/dpdp.json`.

## Layout

| Path | What |
|---|---|
| `src/consentcheck/` | Python package: discovery, fetching, extraction, segmentation, rules baseline, aggregation, report, CLI |
| `src/consentcheck/checklist/` | Checklist files (generated), the M0 rules and the loader |
| `extension/` | Browser extension (Manifest V3) and its tests |
| `tests/` | Python tests, with small invented HTML fixtures |

## License

MIT. See `LICENSE`.

Read the notice before you click agree.
