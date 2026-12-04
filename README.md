# ConsentCheck

ConsentCheck checks what a website's privacy policy and notices tell you, against India's Digital Personal Data Protection Act, 2023 and the DPDP Rules, 2025. It also shows the matching disclosures under the EU's GDPR and California's CCPA.

> ConsentCheck reports what a text discloses. It is not legal advice, and it does not decide whether anyone complies with a law.

## Status

Early development. The checklist, data and models are being built.

## What it will do

- Find a site's privacy policy, notices and contact pages.
- Check them against a checklist of DPDP duties, each tied to its section or rule, and show the sentence behind every answer.
- Show the matching GDPR and CCPA items side by side.
- Run on your own device. The browser extension uses a small model that runs inside the browser, so page text never leaves your computer.

## Layout (planned)

| Path | What |
|---|---|
| `src/consentcheck/` | Python package: discovery, extraction, checklist, models, evaluation |
| `extension/` | Browser extension (Manifest V3) |
| `tests/` | Tests |

## License

MIT. See `LICENSE`.

Read the notice before you click agree.
