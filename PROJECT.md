# Gurmeet Kaur London Opportunities Directory

The directory is a single-page application hosted from the root of `main` on GitHub Pages. `index.html` contains the HTML, CSS, JavaScript and vacancy data. It runs without a build step and loads Leaflet and Esri map tiles in the browser. [Live directory](https://arywanswinter-cmyk.github.io/gurmeet-london-opportunities/)

## Vacancy data

`index.html` holds 194 vacancy records in `const JOBS`. The test suite parses the array as strict JSON. Each vacancy has a stable ID, a direct application URL, a closing date, salary and contract information, an Imperial Wharf (SW6 2ZH) commute, a match rating and application drafts.

| Sector | Category key | Roles |
| --- | --- | ---: |
| Museums | `museum` | 23 |
| Literature & Arts | `arts` | 28 |
| Education & Access | `tutor` | 33 |
| Schools | `school` | 31 |
| Civil Service & Policy | `policy` | 43 |
| Universities | `uni` | 36 |
| **Total** | | **194** |

Keep the protected records when maintaining the directory. `gov-09` is the Gallery 44 Primrose Hill entry with a 10.0 Sovereign Match rating. `gov-19` is the National Education Union secondary education policy role and uses the direct vacancy URL. `uni-19` is the LSE Widening Participation Coordinator role with Alice King as its named contact.

## Directory and application dossier

- The directory supports sector and shortlist views, text search, and distance filtering from Imperial Wharf. Users can sort by distance, match rating or remuneration in either direction. The match tiers are Sovereign Match (1), Top Match (52), Strong Fit (113) and Good Fit (28).
- **Closing Soon** includes jobs due today or on either of the next two calendar dates in the browser’s local time. With the default sort selected, it orders roles by earliest deadline, then highest match score, then shortest distance.
- On desktop, the vacancy table sits beside the Leaflet commute map, which uses the Esri World Light Gray Canvas basemap and offsets markers that share coordinates. On mobile, users switch between the list and map and can open a vacancy in the bottom drawer. Category and job selections support URL hashes such as `#policy` and `#gov-19`. The shortlist is saved in browser storage and can be exported. Each job's Applied checkbox is also saved in the browser.
- The dossier modal offers Cover Letter, Outreach Email and Role & Commute tabs. The 43 policy records each have four Success Profiles (STAR) statements of at least 140 words, for 172 statements total. The Outreach Email tab renders contact provenance from `email_verified` and `email_badge`. The current data has 20 Named Contacts, 40 Verified Desks and 134 Inferred Desks. The last badge directs users to check the application portal.
- `gurmeet-london-application-pack.md` contains the matching 194-role dossier. Generate the Markdown outreach email and cover letter text from `const JOBS` so they match the modal character-for-character. Each vacancy heading starts with its bracketed job ID. The first fenced `text` block contains the email body and the second contains the cover letter.

## Maintenance and verification

When changing the vacancy count, update the Markdown dossier, the initial HTML counters and `EXPECTED_CATEGORIES` and `TOTAL_EXPECTED_JOBS` in `tests/test_utils.py` together with `const JOBS`. Keep vacancy IDs unique and follow the existing sector prefix and two-digit numbering.

Run the suite from the repository root.

```sh
python3 tests/run_tests.py --skip-network
python3 tests/run_tests.py
python3 tests/run_tests.py --regular-chrome
```

The suite has 29 tests across four tiers. It covers the data contract, geographic and content bounds, HTML and Markdown parity, simulated UI workflows and deployment. The offline command skips the two network tests.

The full run checks each vacancy over HTTP and retries uncertain responses in headless Chrome with a temporary browser profile. Add `--regular-chrome` to retry links that remain inconclusive in a visible browser window with its own temporary profile. Both browser passes use Node.js 22 or later and a local install of Chrome, Chromium or Edge. Set `CHROME_BIN` to your browser executable if it is outside the standard locations. The GitHub Pages reachability test runs separately.

For a link that remains inconclusive after the live checks, the suite can use a manual Chrome observation from `tests/chrome_vacancy_evidence.json`. Each record identifies the listing, exact URL, employer, advertised title, application button, observation time, and advertised closing time. Evidence expires 24 hours after observation or at the advertised closing time, whichever comes first. Use timestamps with a time zone and record the earlier time when the advert shows conflicting deadlines. Current evidence of a closure or missing vacancy takes precedence.

Generate a manual Chrome checklist from a network-enabled suite report. Run these as separate commands from the repository root. The suite still writes a report when links are inconclusive and it exits with code `2`.

```sh
python3 tests/run_tests.py --regular-chrome --json-report suite-report.json
python3 -m tests.generate_chrome_observations suite-report.json
```

The generated `observations.json` includes unresolved links and links that relied on dated manual evidence. It pre-fills the listing ID, URL, employer, and title, and leaves the observation fields blank. A valid report with no links to review produces `{}`. Use `--output` to select another filename if `observations.json` already exists.

Check each vacancy in regular Chrome, complete its observation fields, and set `outcome` to `live` or `inconclusive`. Remove any entries you have yet to check from the file you import.

```sh
python3 -m tests.refresh_chrome_evidence observations.json
```

For a live vacancy, supply `url`, `observed_at`, `closes_at`, `employer`, `title`, and `application_button`, using the fields in `tests/chrome_vacancy_evidence.json` as an example. Use the times shown or recorded during the check. The button must read `Apply Now` or `How to apply`. For an unresolved check, supply the exact `url` and `observed_at` with `"outcome": "inconclusive"`. This replaces any earlier live observation for that vacancy. The command only updates listing IDs in the input file, rejects older or conflicting observations, and validates the entire batch before writing.

To import completed observations, rerun all four tiers with regular Chrome, and generate the next checklist in one step, run this from the repository root.

```sh
python3 -m tests.run_chrome_review observations.json
```

The command writes `suite-report.json` and `next-observations.json` in a new directory. Use `--output-dir` to name the new directory. It still creates the checklist when the suite reports inconclusive links and returns exit code `2` for that outcome. An empty checklist lets the workflow run without updating the evidence. An invalid import stops the workflow before the tests run.

To recheck a Chrome checklist, refresh the evidence, and run the same workflow in one step, use the `--recheck-chrome` option.

```sh
python3 -m tests.run_chrome_review next-observations.json --recheck-chrome
```

The option opens the checklist URLs in a temporary visible Chrome profile and saves the new results as `observations.json` in the run directory. A CharityJob advert earns live evidence when Chrome renders the exact vacancy URL, the matching title and employer, an enabled application button, and a future closing time. An access check, missing evidence, or expired deadline produces an inconclusive observation. These observations go through the same dated evidence import before the full suite runs.

The vacancy check fails on a confirmed missing or closed vacancy, or a redirect that loses the direct vacancy page. It reports unresolved access errors as inconclusive, including when the browser cannot start and there is no usable dated evidence. The full runner exits with code `1` for failures or errors and code `2` when the only remaining issue is inconclusive verification. Use `--json-report` to save live and manual verification details for each vacancy.

After updating the HTML or Markdown, refresh both Desktop mirrors and confirm matching SHA-256 hashes.

```sh
cp index.html "$HOME/Desktop/gurmeet-london-jobs.html"
cp gurmeet-london-application-pack.md "$HOME/Desktop/gurmeet-london-application-pack.md"
shasum -a 256 index.html "$HOME/Desktop/gurmeet-london-jobs.html" \
  gurmeet-london-application-pack.md "$HOME/Desktop/gurmeet-london-application-pack.md"
```
