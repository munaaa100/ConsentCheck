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
.venv/bin/consentcheck sample build -o frame.csv --skip-play   # Tranco .in domains and NIFTY-500 sites
.venv/bin/consentcheck sample flag --frame frame.csv -o flagged.csv   # mark piracy, betting and adult sites
.venv/bin/consentcheck sample pilot --frame frame.csv -o pilot.csv
.venv/bin/consentcheck crawl --frame pilot.csv --manifest manifest.csv --data data/snapshots --render
```

The frame lists Indian country domains from the Tranco list (government, education and general strata), and the websites of NIFTY-500 companies (optionally also the developer sites of top free apps on Google Play India), each with a sector and the rule that gave it. `sample flag` marks piracy, betting and adult sites by keywords, with `--pages` for home page titles and `--review` for decisions that override the keywords; flagged sites stay in the frame, so a study can report with and without them. The crawler finds the policy, notice and grievance pages of each site, stores their text and raw page under `data/` (not in git) and appends one row per document to a manifest: domain, URL, kind, fetch time, status, SHA-256 of the text and language. A site that refuses us is logged as `blocked` and left alone; robots.txt is read first and obeyed, and no site gets more than one request per second.

### Annotation tool

A local page for labelling sentences against the checklist, and a validator for the files it writes. It binds to 127.0.0.1, loads nothing from the network, and writes files outside this repository.

```bash
consentcheck annotate serve --gold ../BTP-DRAFT-REPO/corpus/gold --round pilot --annotator A1 \
    --manifest ../BTP-DRAFT-REPO/corpus/gold/pilot/manifest.csv --data ../BTP-DRAFT-REPO/data/pilot
consentcheck annotate validate ../BTP-DRAFT-REPO/corpus/gold/pilot/A1 \
    --manifest ../BTP-DRAFT-REPO/corpus/gold/pilot/manifest.csv --data ../BTP-DRAFT-REPO/data/pilot
```

The page shows each document's sentences under their headings, a checkbox per checklist item, a label per item for the whole document, notes, hesitations and an active-time timer. It never shows or suggests a label from a model. "Fill from my sentence labels" fills only fixed `na`, `absent` for items with no tagged sentence, and the evidence list from the annotator's own tags; `present` and `partial` are always typed by the annotator. By default the server is blind: it cannot open another annotator's folder. The item ids and the document kinds they apply to come from the checklist YAML (`--checklist`, or `$CONSENTCHECK_CHECKLIST`, or `BTP-DRAFT-REPO/docs/checklist.yaml` next to this repository). `--manifest` and `--data` take either the crawler's manifest or the pilot manifest. The file format and the 13 validator rules are in the project's annotation guideline.

### Transfer data

```bash
python -m consentcheck.convert c3pa   --raw path/to/C3PA_Dataset --out data/transfer/converted --html
python -m consentcheck.convert opp115 --raw path/to/opp115 --out data/transfer/converted
python -m consentcheck.convert mapp   --raw path/to/mapp   --out data/transfer/converted
python -m consentcheck.convert report --out data/transfer/converted --checklist checklist.yaml
```

The converters turn the labels of C3PA, OPP-115 and the English half of MAPP into checklist item ids, following `src/consentcheck/convert/crosswalk.yaml`. A converted unit says that its text addresses an item and how close the source label is to it (equivalent, partial or related); it is training data for our own models and never a gold label. Each source gets a JSONL file and a manifest with counts and the licence note. The datasets are downloaded by hand from their owners, keep their own licences (C3PA's repository has none, so its converted data stays private), and are never committed.

### Training

```bash
python -m consentcheck.train corpus --roots data/snapshots data/wayback --exclude-splits splits.csv --out corpus.jsonl
python -m consentcheck.train transfer --converted data/transfer/converted --out transfer.jsonl
python -m consentcheck.train gold --annotations annotations/A1=manifest.csv=texts/ --splits splits.csv --out gold/
python -m consentcheck.train baseline --gold test.jsonl --out m0.jsonl
python -m consentcheck.train score --gold test.jsonl --pred m0.jsonl --out m0-score.json
```

`corpus` gathers unlabelled policy texts for domain-adaptive pre-training, leaving out the development and test sites. `transfer` turns the converted corpora into multi-label training examples with a mask for the items each source cannot reach. `gold` turns complete annotation files into `train.jsonl`, `dev.jsonl` and `test.jsonl` by the frozen site split. `baseline` runs the rules (M0) sentence by sentence, and `score` reports per-item precision, recall and F1 at sentence and document level with bootstrap intervals over documents. `notebooks/pretrain.py` and `notebooks/finetune.py` are notebooks in percent format (`# %%` starts a cell) and run on a Kaggle GPU: masked-language-model pre-training of ModernBERT-base on the corpus, then transfer training, fine-tuning on the gold training split and per-item thresholds chosen on the development split.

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
| `src/consentcheck/annotate/` | Annotation page, annotation file store and validator |
| `src/consentcheck/convert/` | Converters for C3PA, OPP-115 and MAPP |
| `src/consentcheck/train/` | Training data, rules baseline at sentence level, scoring |
| `notebooks/` | Kaggle notebooks (percent format) for pre-training and fine-tuning |
| `extension/` | Browser extension (Manifest V3) and its tests |
| `tests/` | Python tests, with small invented HTML fixtures |

## License

MIT. See `LICENSE`.

Read the notice before you click agree.
