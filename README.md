# SA remote board

Collects remote jobs from open feeds, screens each one for South African eligibility, converts the working hours to SAST, and estimates monthly take-home in rand after SARS tax. A static page in `docs/` shows the result. A nightly GitHub Action refreshes the data for about R0.

```
sources (Remotive, Remote OK, We Work Remotely, Himalayas)
   -> dedupe, drop listings older than 30 days
   -> rules screen: Open / Likely / Unclear / Excluded, with a quoted reason
   -> optional Claude second opinion on Likely and Unclear (quote must appear in the listing)
   -> hours: explicit or assumed time zone converted to SAST, late-night flag
   -> pay: USD parsed, converted to ZAR with live rate, SARS tax applied
   -> docs/jobs.json  ->  docs/index.html
```

## Run it

```bash
pip install -r requirements.txt
python -m unittest discover -s tests -v            # 29 tests, no network needed

python -m pipeline --no-llm                        # live sources, rules only
ANTHROPIC_API_KEY=... python -m pipeline           # live sources, rules + Claude on unclear cases
python -m pipeline --offline tests/fixtures/sample_listings.json --out docs/jobs.json --no-llm   # sample data

python -m http.server -d docs 8000                 # open http://localhost:8000
```

If every source fails, the pipeline exits with code 2 and leaves `docs/jobs.json` untouched, so the site keeps the last good data.

## Deploy

1. Push to GitHub.
2. Settings > Pages > deploy from branch `main`, folder `/docs`.
3. Settings > Secrets and variables > Actions > add `ANTHROPIC_API_KEY` (optional; without it the rules run alone).
4. Actions > nightly > Run workflow. It then runs every day at 05:17 South African time.

## Settings (environment variables)

| Variable | Default | Meaning |
|---|---|---|
| `USD_ZAR` | 18.0 | Fallback exchange rate |
| `FX_LIVE` | 1 | Set 0 to skip the live rate lookup |
| `HOURS_PER_WEEK` | 30 | Used to turn hourly pay into monthly |
| `ANTHROPIC_MODEL` | claude-haiku-5-5 | Model for the second opinion |
| `MAX_LLM_CALLS` | 150 | Cap per run, which also caps cost |
| `MAX_AGE_DAYS` | 30 | Drop older listings |

## How eligibility is decided

| Label | Meaning |
|---|---|
| Open | The listing or its location says worldwide, Africa, South Africa or any country, and nothing rules you out |
| Likely | No limit stated, with signs of contractor or global hiring |
| Unclear | No signal, or the listing contradicts itself |
| Excluded | US or other region only, work authorisation, residence or clearance required. Removed from the board and counted in the summary |

The model can only change a label if it returns a quote that appears word for word in the listing. A firm call without a verifiable quote is downgraded one step.

## Known limits

- **Source field names are unverified.** The fetchers in `pipeline/sources.py` were written from public documentation, and the build environment could not reach the providers to check. Run once and read the per-source counts on stderr. A source returning 0 means its field names or URL need a fix. The other sources are unaffected.
- **Terms of use.** Remotive and Remote OK ask for attribution and a link back, and ask you not to call their APIs often. The page credits each source and links to the original listing. One run a day is light. Read each provider's current terms before you launch publicly, and drop any source whose terms do not suit you.
- **Tax figures are estimates.** SARS 2025/26 brackets, primary rebate only, no medical credits, no deductions. Update `SARS_BRACKETS` in `pipeline/config.py` each March. Not tax advice.
- **Pay is the low end of the listed range** for sorting and the minimum filter. Non-USD pay is shown but not converted.
- **Hours** are converted using today's daylight-saving offsets. South Africa has none, so US hours move by an hour twice a year.
- **Scam signals** are keyword flags, not verification. Flagged roles are hidden by default.
- **Duplicated logic.** The take-home calculation exists in Python (`pipeline/pay.py`) and JavaScript (`docs/index.html`) so visitors can change the rate and hours. Both read the brackets from `jobs.json`.

## Layout

```
pipeline/   config, sources, eligibility rules, llm second opinion, hours, pay, run
tests/      unit tests and sample listings (fictional)
docs/       index.html and generated jobs.json (served by GitHub Pages)
.github/    nightly workflow
```
