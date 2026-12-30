# Fallen Angel Scanner

A research scanner for listed equities in the US, UK, Germany, Poland and Israel. Its goal is to find companies whose shares fell recently, whose finances and competitive position can withstand the setback, and whose sourced recovery case could support at least +50% within one year or +100% within two years. A +50% six-month case qualifies too. Research watches are explicitly distinguished from documented conditional cases with 6/12/24-month horizons. It does not predict returns or guarantee survival or continued listing.

Policy v5 separately requires evidence for financial survival, business durability and valuation upside. Documented cases need sourced reviews of five-year customer demand, competitors, technology substitution, partner bypass, regulatory direction, pricing power and structural decline, each with identified risks. A measurable progress checkpoint is due within 90 days and an opportunity-cost review names a benchmark and reassessment rule. The five-year resilience and 24-month funding reviews, comparable higher historical price and hard exclusions remain mandatory. A prior price is not fair value, and waiting longer cannot rescue a structurally impaired business. These are evidence requirements, not an automatic judgment that a company's moat is safe.

## Daily US recovery watch

The scheduled [Daily US recovery watch](.github/workflows/daily-us-recovery.yml) uses `recovery_watch.py`. It compares each completed, distribution-adjusted close with the highest close in each of the preceding 10 and 21 trading sessions. A gradual loss over about a month qualifies even if no ten-session drop meets the threshold. A simultaneous crossing keeps the short-window reference, and a continuing decline counts once. The detailed report shows the actual number of trading sessions from peak to trigger.

A 30% decline starts the main review. Early alerts require a stable 63-session pre-drop median at least 30% above the current price. The 15% watchlist also checks the remaining drawdown. Eligibility checks, research holds and the ten-company digest limit still apply. The price trigger alone does not establish a valuation.

### Business outlook in the daily digest

The email leads with **What changed**, including the new assessment. **Your price pattern** requires a stable 63-session range, an initial drop of at least 30% and at least 30% back to the pre-drop median. **Other stocks to watch** covers the remaining leads. A price match alone says nothing about survival or likely returns. The detailed calculations, source links and risk checks stay in `research.html` and `digest.json` in the run artifacts.

**Next 2–3 months** prioritizes Interesting price matches with an expected business milestone in the next three calendar months. An exact date or full month must be future as of the New York review date and fit entirely in the window. The date must appear in the same matched SEC passage as the documented business change. Wording checks can miss events or misunderstand context. **Longer watch** requires an Interesting price match with at least 50% back to the median and either later or unknown timing. Two higher closes break research ties. These windows prioritize what to investigate. They predict neither the gain nor when it might happen.

An unchanged **Wait** gets a short mention at the end. New skips appear once, then stay out of the email until an important change. The subject counts visible names. The ten-company research limit still includes omitted names. The scanner compares each finalist with its last substantial mention, even across gaps, using `digest_history` in the delivery state. New results, risk evidence, a changed verdict, a new support signal, a move from below a falling 50-day average to above the average, or a cumulative 10% move in adjusted closing price can bring a repeat to the top. A missing comparison price disables that price trigger. This covers companies that reach the shortlist again.

The scanner counts how often adjusted closing prices were at least 40% above the latest completed close in five years. Half or more of sessions strengthens the historical case, while fewer than one in five suggests a rare high. A full benchmark calendar with no missing closes is required. The scanner also flags erosion if three or more of the four annual median comparisons fell and the latest median is at least 20% below the higher of the first two years. These are unvalidated research preferences. They do not measure recovery odds.

The scanner ranks historical evidence before research. It reorders finalists using issuer evidence, then incorporates outside warnings. A documented business change already underway needs a matching issuer passage. A generic checkpoint earns no credit. **Interesting** requires that change, a recurring higher range, at least 30% to the stable median, positive operating margin and operating cash flow, a financing breakdown and no current downtrend or operating warning. **Possible** is a weaker case with a documented change. **Wait** includes incomplete evidence and holds. **Skip** flags poor historical fit or serious concerns. These labels prioritize research only. A newer earnings release may explain a hold and cannot clear it.

The existing filing review and watchlist release note check four long-term questions alongside the setback and recovery evidence.

| Field in `business_reviews` | Question |
| --- | --- |
| `customer_need_5y` | What evidence suggests customers will still need this company's product in five years? |
| `technology_relevance` | Could a new technology replace the product or remove its advantage? |
| `partner_bypass` | Could a supplier or partner reach customers directly and cut the company out? |
| `regulatory_direction` | Which rules help or hurt market access, costs or supply, and where? |

Each answer is marked support, risk, mixed or unknown. The scanner checks each cited passage against an individual dated SEC document and keeps the reason, quote and source in the run's `digest.json`. A match verifies the text only. Independently check the interpretation, customer experience, competitors and current law before relying on a finding. Watchlist notes use only the opening excerpt of an earnings release.

A supported lasting threat in any category or a structural setback triggers **Structural risk**. A full review can show **Possibly temporary** only when it finds a time-limited setback and support across all four checks. Other combinations stay **Duration unknown**. An existing research hold takes precedence. The checks run after shortlisting, under the shared spending limit.

### Customer, competitive and regulatory research

The scheduled US digest can include up to 10 eligible companies. The original filters, issuer research holds and watchlist ranking still apply. The limit is a ceiling. A candidate may have financial data, a filing review, a short release note, a web review or a combination. Held companies retain their warnings.

Up to four eligible uncached companies per run get fresh searches through the OpenAI Responses API. The footer distinguishes fresh, reused and unfinished checks, and reports how many have usable sources. A completed search can yield no usable findings. The separate filing count includes AI reviews of full filings and earnings excerpts, including cached reviews. Each web request can use up to three hosted actions.

Searches use selected news, industry, customer and public authority sites. The first question asks what financial or trade reporters linked to the fall. A **possible reason** requires a report dated between the peak and the initial alert, inclusive. Other dated findings cover competition, orders, customer feedback and regulation. A later order can help explain the outlook but cannot explain an earlier fall. Outside warnings can flag risk. Favorable reporting cannot lift a hold or upgrade a verdict.

The scanner checks the publication date supplied by the model, the topic's approved domains and either a same-line API citation or an exact link in the search results. It excludes the known issuer domain. These checks cannot verify the article's contents, publication date or causation. Individual experiences are anecdotal. Each search gets the topic-specific source rules and a separate business question. The Actions log records the topic and rejection reason without storing raw answers or rejected URLs.

The email distinguishes companies with rejected sources from searches that found no qualifying evidence. When an explanation is missing, the digest can compare the share move with its sector fund from the price peak to the original alert. That comparison is separate from the latest quote. The digest preserves warnings about lower operating margins or operating losses even when a release highlights sales growth.

The run artifact shows the date checked. Results can be reused for six subsequent calendar days for the same issuer. A reported reason is specific to one peak and trigger date pair. The scanner will retry after expiration when the name reaches an available slot. It identifies pending checks and failures. Only public issuer details and the two market dates go into web requests.

The daily US job uses [shared limits](recovery_limits.py) for filing, release and web research. These share a $5 monthly cap. The ledger records millionths of a US dollar and reserves funds before calling the API. Uncertain failures retain the reservation. The email reports scanner ledger estimates, including reserves. At the scanner’s assumed $0.01 per search action, 4 companies × 3 searches × 21 sessions would use $2.52 in search fees alone. Budget and time limits may defer work. No extra API key is required.

For documented recovery cases, replace the former `customer_need` entry with a sourced `customer_need_5y` assessment. Add `partner_bypass` and `regulatory_direction` alongside the existing reviews. Each needs a finding, identified risks, dated sources and the existing review status. Model-generated notes cannot clear this requirement.

See [current status](Current_status.md) for the latest decision and open checks.

## Run

```sh
python -m pip install -r requirements.txt pytest
python -m pytest tests test_email_generation.py test_fresh_crash_bucket.py -q --import-mode=importlib -p no:cacheprovider
python scanner_entry.py
```

`scanner_entry.py` is the production entry point. With `SENDER_EMAIL`, `RECEIVER_EMAIL` and `SENDER_PASSWORD` configured it sends email. The scheduled workflow runs on weekdays at 18:30 UTC (20:30 Warsaw during summer time, 19:30 during winter time).

For a small validation run without email or additions to the paper ledger:

```sh
python scanner_entry.py --tickers TTD,LULU,AZN.L --no-email --no-paper --output-dir validation
```

These tickers illustrate software use; they are not recommendations. `--no-email` by itself still records genuine selections to paper tracking. `--no-paper` disables those additions. `--output-dir` directs reports and run-state files to that directory. Imports and `--help` do not download index universes. The CLI handles UTF-8 output on Windows.

## Selection process

1. **Eligible security:** configured USD market-cap and liquidity floors; listed equities; biotech exclusions retained.
2. **Recent price decline:** at least a 20% fall across exactly 21 price intervals or from a peak within the latest 63 trading intervals, roughly three trading months. Dated peaks must also be within 100 calendar days; the latest price cannot be over seven calendar days old. Old declines without a new qualifying fall no longer enter by default. Missing rows are not dropped to manufacture a recent window. Drawdown and price shape account for reported cash distributions; execution prices, liquidity and valuation still use quoted prices. Unreported or noncash actions may still require reconciliation.
3. **Financial evidence:** current balance sheet, operating cash flow, capex, earnings, interest and debt. Four consecutive quarters form TTM data; annual fallback is explicitly labeled. Missing figures stay missing.
4. **Solvency:** statement debt/equity, interest coverage, net leverage, cash burn and stressed coverage of current debt. Hard financial exclusions cannot be offset by favorable technicals. A raw risk score of 4 is no longer compressed to 3.
5. **Research watches:** positive current cash flow and at least three consecutive positive annual cash-flow periods. Generic base sensitivity of at least +20% and bull sensitivity of at least +50% identifies a watch for further work. It does not establish a one-year recovery thesis. Both thresholds apply, so a bull sensitivity over +50% can still fail the base requirement. Reverse sensitivities show the equity cash flow or multiple the configured upside goal would require.
6. **Documented recovery case:** requires current sourced research on the cause, competitive/technology durability, a measurable catalyst, invalidation, progress checkpoints, opportunity cost, and company-specific bear/base/recovery valuations including dilution. The catalyst and target must lie ahead within 730 days. Cases dated within 365 days require at least +50%; cases dated 366-730 days require at least +100%. Covered solvency gates, positive current operating earnings/cash flow, current SEC publication checks and the six funding/listing/resilience reviews remain mandatory. Records expire after 30 days and must match current statement periods and the exact latest filing accession. A documented case can pass its own valuation thresholds even if the generic sensitivity does not. It remains conditional research, not a recommendation or calibrated probability.

The main shortlist uses fundamental scenarios, rather than treating a return to a past share price as fair value. Historical recovery helpers remain for compatibility but do not determine the new shortlist. After safety filters, report-size limits prioritize documented cases and then use fixed financial criteria. They never loosen assumptions to fill a report. An explicit resolution in a headline removes only that headline's resolved risk mention; it does not clear holds, verify compliance, or establish a recovery catalyst.

See the [historical validation plan](BACKTEST_PLAN.md) for how to test the scanner against simpler alternatives. The backtest has not been implemented.

`recovery_cases.json` initially contains no issuer claims. [RECOVERY_CASES.md](RECOVERY_CASES.md) defines how reviewed research is recorded; it is not automatically filled with invented forecasts. US SEC metadata checks are live, but reading and reconciling source contents still requires research. Non-US listings can remain research watches while their local sources are unresolved; they cannot become documented cases through absent SEC coverage.

The separate scanner entry point includes an optional [OpenAI research pilot](OPENAI_RESEARCH_GUIDE.md): add the repository secret `OPENAI_API_KEY` to research up to three companies per UTC day and receive a compact email with at most ten companies total. Missing keys and failures are visible. AI briefs remain research leads; they cannot clear holds, change admissions or enter the paper portfolio. Usage is bounded by calls/tokens/tools, not a guaranteed dollar cap. Research and token usage are saved in the public repository; credentials are never included.

Each run produces `recovery_review.md` with the specific missing evidence and configured upside requirements for selected watches. Email subjects report documented cases and research watches separately. `research_report.json` preserves both ticker lists and case details. New paper observations store the research-case status and fingerprint as they were at selection; earlier observations remain unchanged. Policy v3 lowers the recovery/bull threshold from +100% to +50%; it retains the +20% base threshold and all financial, filing and sourcing requirements. This creates a new financial-policy fingerprint and must not be pooled with older cohorts as if selection rules were unchanged.

## Reports and review queues

Each completed run writes `research_report.md` and `research_report.json`, including exclusions, missing evidence, statement period ends, source row labels, scenario inputs and a policy fingerprint. The daily workflow preserves and commits these alongside paper observations. It also uploads artifacts before attempting the state commit.

- `EXCLUDE`: at least one covered financial check breached policy.
- `UNVERIFIED`: required evidence is missing, stale, inconsistent or unusable. It cannot enter the ordinary-company shortlist.
- `SPECIALIST_REVIEW`: a bank, insurer, REIT, other financial business or real-estate company needs a different model. Ordinary-company ratios do not qualify it for the shortlist.
- `REVIEW`: covered checks did not breach policy, but known questions remain. For indebted companies this includes debt due in months 13–24, covenants and committed facilities. Shortlisted names with this status display WATCH.
- `SCREEN_PASS`: only the covered checks passed. This does not verify all risks or establish investment suitability.

No paid data subscription is required to continue. Each run also produces `filing_review.md`: a focused queue with issuer website/public filing links and the exact evidence still needed. US candidates link to SEC EDGAR; UK candidates to FCA/Companies House; Israeli candidates to MAYA; Polish candidates to KNF's official source directory; German candidates to the Company Register (some deposited documents may carry fees; issuer investor-relations reports are another starting point). Routes follow the listing market, so confirm issuer identity and reporting jurisdiction. These links are starting points and do not automatically verify or upgrade a financial status.

An empty shortlist is valid. Price-decline alerts are watch prompts, not instructions to average down. Their financial thesis must be reassessed. Legacy non-USD price baselines without verified quote units are skipped rather than compared across ambiguous units.

`review_holds.json` records sourced manual findings that block ordinary-company selection with decision `event_review`, before deduplication or provider requests. The research audit and filing queue retain the reason, dated sources and release condition. Holds do not expire automatically: resolve them only with recorded evidence after the condition is met. This is a small manually maintained registry, not a comprehensive corporate-action or latest-publication feed. No record does not mean no event. Existing paper snapshots remain historical observations and are not rewritten by a later hold.

## Automated official filing checks

US candidates that pass the financial-evidence gates are checked against the SEC ticker/exchange mapping and submissions API before selection. The checker confirms ticker/CIK identity, compares all three provider statement period ends with the latest periodic filing, and flags covered current-report items, merger forms and financial-report amendments. New results/outlook disclosures after the latest periodic filing require review, even when a provider news feed is empty. This detects publication metadata; it does not read or interpret the filing bodies or attached earnings releases.

- `METADATA_CHECKED`: the covered metadata checks found no unresolved flag. It does not verify financial amounts, covenant terms, debt maturities, guidance or a recovery thesis.
- `REVIEW_REQUIRED` / decision `filing_review`: newer statements or covered events need reconciliation; the company is held out of selection and its valuation target is suppressed.
- `UNVERIFIED` / decision `filing_unverified`: access, identity, schema or coverage could not be established. The company is held out of selection. HTTP 403 and missing mappings never become empty successful searches.
- `NOT_COVERED`: supported non-US listing suffixes continue through the existing financial screen with WATCH review labeling and local-regulator links. They do not receive a verified SEC status.

Coverage is limited to merger forms in the last 365 days and specified 8-K/6-K items in the last 180 days. Older unresolved situations, guidance only on an issuer website, and events not identifiable from filing metadata can still be missed. Read `sec_filings.py` for the exact forms/items. The manual holds remain necessary and never clear automatically. Known event flags can be resolved in `sec_filing_reviews.json` only for an exact `10-digit CIK:accession` key, with `reviewed_at`, `source_url` matching that filing, and a substantive `finding`. A new accession or amendment requires a new review. Resolving an event cannot bypass stale statement dates or unavailable SEC access.

Every checked candidate retains dated sources and findings in the JSON/Markdown report and filing queue; selected paper snapshots retain the filing check as observed at selection. Emails show filing holds even when no stocks qualify. These added selection rules distinguish new observations from earlier cohorts even if their financial-policy fingerprint is unchanged.

The daily GitHub Actions job restores a public-response cache. Submissions expire after 15 minutes and ticker mappings after seven days; expired cache is never used as clearance when a source is unavailable. Requests are sequential, throttled below two per second and bounded by timeouts/retries. Optional repository variable `SEC_USER_AGENT` overrides the application identity; otherwise the daily scan uses its configured sender address as SEC contact identification. The address is sent to the SEC in the HTTP User-Agent, never printed in reports. Outside the workflow, `SEC_CONTACT_EMAIL` can supply contact identification; without it the public repository URL identifies the application. No paid API key is required. See the [SEC API documentation](https://www.sec.gov/search-filings/edgar-application-programming-interfaces) and [fair-access guidance](https://www.sec.gov/about/developer-resources).

Pushes to main also run a separate live SEC access health check on GitHub's runner, alongside offline tests. Its artifact records access status for LCII/LRN/SFD; it sends no email and changes no scanner or paper state. A failed health check is visible in Actions and must not be interpreted as a passed integration. Local access can differ from runner access. To probe manually:

```sh
python sec_filings.py --probe-output sec_source_probe.json
```

## Financial model and policy

### Filing contents and research findings

The daily run now fetches bounded filing bodies for final selections and filing/event holds, including the latest periodic report, an available annual report and recent current reports. It can follow one same-issuer, same-accession HTML exhibit. The default limit is 12 issuers, three primary documents plus one exhibit each, with a 12 MiB limit per document. Selections are processed first, then risk-score near misses that have covered financial checks and pass the generic upside screen, then sourced review holds, then other eligible cases. This research priority never changes admission, risk scores or holds; hard financial failures do not enter the near-miss queue. Deferred work and unavailable sources remain explicit. Downloads share SEC throttling and contact identification. Decoded public filing bodies are cached privately under `.sec-cache` for up to seven days; amendments use new accession URLs. Headers/contact details are never cached or published.

`filing_contents.md` and the JSON audit provide source URLs, retrieval times, decoded-content fingerprints and paragraph/table block locations for liquidity, debt, covenants, going concern, listing/transactions, dilution and outlook. Hidden inline-XBRL data and scripts/styles are excluded. Extracted amount/date tokens retain raw context; they are not a complete repayment calendar, normalized financial statement or legal interpretation. Negations, conditional clauses and ordinary risk boilerplate are not classified as actual defaults. This index never clears a hold or upgrades a recovery case. The live Actions probe verifies the latest primary filing body for each of LCII/LRN/SFD; its deliberate document-budget deferrals are visible.

After priority cases, remaining filing-review slots rotate through a ticker-sorted routine queue by a full batch each UTC day. Repeated runs on the same day use the same order. With an unchanged queue and available slots, this prevents the first issuers from repeatedly consuming the budget while later names remain deferred. Priority cases still come first and can consume all slots; deferral never implies clearance.

Manual source-backed `review_notes` in `review_holds.json` appear in the filing queue and review email, while the hold remains pending. Notes must cite a matching dated source in that record. This separates incremental research findings, including possible financing improvements, from a completed recovery thesis.

[research_policy.json](research_policy.json) holds the research thresholds and valuation assumptions. [FUNDAMENTALS.md](FUNDAMENTALS.md) explains calculations, source coverage and limitations. The original [review](SCANNER_REVIEW.md) is retained as historical context.

Statement amounts use `financialCurrency`; price amounts use quote metadata. Size, liquidity, cash/market-cap and net-debt/market-cap comparisons use USD. FX uses a timestamped valid Yahoo observation no older than seven calendar days and is cached for the run. Missing/unsupported currencies and unavailable FX skip the candidate.

GBp/GBX and ILA quote units are explicitly reconciled, including repair-mode changes to major currency units. Minor-unit market cap is checked against shares outstanding and the quote price. Cash/debt in the report are USD; share prices remain in quote units. Liquidity uses the scan's FX rate, rather than a historical daily-FX average. Supported major currencies: USD, GBP, EUR, PLN, ILS, CHF, CAD, AUD and JPY.

## Forward paper tracking

Final selections are appended to `paper_tracking.json` independently of email delivery. A ticker/day snapshot is immutable and stores financial evidence, policy, solvency status and valuation assumptions. Re-running the same day does not rewrite it. The scheduled workflow refreshes observations and commits the ledger and [readable report](paper_tracking_report.md).

```sh
python paper_tracking.py
```

The hypothetical entry is the first session after the UTC selection date, at its adjusted open. Only sessions before the refresh date are used, avoiding incomplete bars. New documented cases exit at the first usable session on/after their saved valuation deadline, within their 183/365/730-day band. Legacy selections and generic watches retain their one-year observation horizon. A failed one-year observation is never extended to two years to improve its outcome. Interim marks use the latest close. Reports show total return, elapsed time, annualized comparison, and matched-date SPY comparison for USD observations. Annualization does not promise repeatable returns. Returns are split/dividend adjusted in the listing currency, before costs, taxes and slippage. This is forward observation, not a portfolio simulation. No currency conversion is performed. Performance method v4 recalculates older metrics with their original one-year horizon; immutable selection snapshots are not upgraded.

The ledger distinguishes reaching +50% at a daily close from ending twelve months at +50%, and retains the same two measures for 2x. Failed histories remain unverified; stale prices and large data gaps are flagged. This retains possibly delisted names but does not supply missing delisting proceeds, so it cannot yet establish an unbiased success rate. Daily observations of the same stock are correlated; policy versions must not be pooled as if they were one unchanged strategy.

Tracking begins when a successful scheduled scan selects candidates. There are no backfilled picks or claimed investment results.

Paper performance method v2 rejects duplicate session dates, unusable closes, contradictory supplied OHLC bounds and gaps over ten calendar days within the holding window. It does not infer every exchange trading session or supply missing delisting proceeds. An entry and a year-end quote alone cannot establish a completed outcome. Previously completed observations without the current method version are rechecked on the next refresh; selection snapshots remain unchanged. Completed observations assessed under the current method stay frozen.

Method v5 resolves the next regular entry session from a published exchange calendar and the listing-local selection date. Missing bars or opens leave that observation unverified; the next available quote does not substitute. The dated closures in `paper_sessions.py` cover US listings (2025–2028), LSE/Xetra/TASE (2026–2028) and GPW (2026–2027). An unsupported listing/year is unverified. Keep the calendars current; unrecorded emergency closures can also leave an entry unverified. The calendar change covers entry, not a full holding-window session audit.

The daily refresh also writes `paper_tracking_summary.json` and a cohort table in `paper_tracking_report.md`. These separate the financial policy, price-screen cohort and research status recorded at selection; missing legacy labels remain explicit. Each cohort shows observation and unique-ticker counts, pending/tracking/unverified counts, completed observations, touches and twelve-month exits at +50% and 2x, and exits below entry. Performance method v3 adds the +50% observations and refreshes older completed performance; original selection snapshots and policy labels remain unchanged. Only completed observations under the current performance method contribute to those outcome counts. Repeated ticker/day cohorts are correlated, unresolved outcomes are retained, and neither these counts nor a small sample establishes a success probability, a bankruptcy rate or a delisting rate. Policy labels do not capture every change to code, sources or manual holds; inspect recorded evidence before combining observations for research.

Benchmark method v1 compares USD observations with dividend/split-adjusted SPY, a broad US large-cap benchmark, using the stock's exact entry-session open and mark/exit-session close. [Fund issuer description](https://www.ssga.com/us/en/intermediary/etfs/state-street-spdr-sp-500-etf-trust-spy). Missing endpoints, duplicate dates, unusable closes, large gaps or contradictory supplied OHLC leave the comparison unverified; dates are not silently shifted. Source failure preserves the stock observation. Non-USD quotes remain explicitly unsupported rather than compared across currencies. One benchmark request is shared across pending observations. Completed matched comparisons freeze separately from core stock performance; older completed stock metrics are not rewritten to add a benchmark. The report shows stock return minus SPY in percentage points, not risk-adjusted alpha. JSON cohorts retain completed verified/outperformed comparison counts; repeated observations remain correlated. Foreign-market benchmarks, FX conversion and delisting-proceeds coverage still need work.

## Validation and remaining work

For an independent research run, open **Actions → Research-only universe scan → Run workflow**. Leave `tickers` empty for the configured universe, or enter a comma-separated subset. This workflow uploads its reports without sending email, appending paper selections or committing scanner state. The initial addition of this workflow also runs it once on main.

`scan_coverage.json` checkpoints the requested symbols, processed count, outcome counts and source gaps every 25 symbols. A stopped run retains `completed: false`. Completed research reports include these coverage counts. Configured or fallback index lists are not the whole market; missing quotes, currency verification and insufficient history are data gaps, not evidence that a company failed the investment criteria. Some price/liquidity outcomes combine a screen rejection with unusable price/volume evidence and are labeled accordingly.

Quote/ticker objects are reused between stages only within one run, with observation times retained in the company audit. They are cleared on success or failure and never carried into another run. This avoids redundant Yahoo quote requests after a large universe scan. An incomplete quote without a currency is a source failure, not a zero-valued company. `scan_scope.provider_health` exposes price-source gaps and company-analysis exceptions. If at least half of ten or more price observations or company analyses fail on those covered source/error checks, the run preserves its report and fails before email or new paper entries. This is an operational outage threshold, not a financial rule; lower error counts and missing statement evidence remain visible and do not establish full coverage. Completed financial analysis is checkpointed before optional filing-content collection.

Offline regressions cover currencies, corporate actions, data gaps, period alignment, solvency gates, valuation arithmetic, production integration and paper tracking. Push/PR CI tests Python 3.10 and 3.12 without sending email. SciPy is required by yfinance repair mode and is declared in requirements.

Remaining investment-research work: interpreting filing contents/covenants and 13–24 month maturities, broader event/publication coverage, sector/jurisdiction-specific financial models, sourced recovery catalysts, defensible peer multiples, and empirical validation. Yahoo statement data does not establish an issuer's going-concern assessment, restricted-cash availability or complete debt obligations. See FUNDAMENTALS.md before treating any output as investable.

Price-history repair is not proof of correctness. When full OHLC bars are present, the history adapter rejects contradictory bounds (for example, a repaired close below the day's low) as a source error rather than dropping rows, clamping prices or manufacturing a decline. Consistent bars can still be wrong; this check does not replace independent price verification.

## Independent disclosure follow-up

The existing daily Actions run also checks `disclosure_watchlist.json`, initially PNR, ASB.WA and LZB. These checks run before stock screening, including for held companies and names outside the price screen. SEC checks compare the latest periodic filing and covered current reports; ASBIS checks its issuer financial-report index for the configured quarter. ASBIS links require manual content review and do not establish regulatory coverage. Expected dates are research checkpoints, not guaranteed publication times; LZB has no confirmed next date configured.

`disclosure_watch.json` and `disclosure_watch.md` record source times, documents, new links and unresolved questions. `disclosure_watch_state.json` retains comparison history between successful daily runs. A first observation establishes a baseline; subsequent new documents, an already-listed expected report on first observation, or the first overdue checkpoint can trigger the normal report email even with no candidates. The first overdue checkpoint means the target report was not confirmed by this checker, not that the issuer failed to report. Source failures remain explicitly `UNVERIFIED`; previous metadata is never presented as current clearance. They appear in artifacts and any otherwise-generated daily email, but do not independently trigger email. This is a daily check, not immediate or guaranteed notification delivery.

New disclosures never clear holds, approve financial evidence, change valuations or create paper selections. Review the linked documents and reconcile the question before changing a research case. The existing scan's provider-outage guard can still prevent email; Actions preserves the disclosure artifacts. No additional server, schedule or paid API is required.

For a standalone check without scanning, sending mail or changing the paper ledger:

```sh
python disclosure_watch.py --output-dir disclosure-output
```

To include it in a research-only scan, add `--watch-disclosures --no-email --no-paper` to `scanner_entry.py`. Push CI preserves a separate live disclosure probe alongside the SEC access results; unavailable sources are recorded in its JSON, rather than treated as successful financial verification.

Daily emails now include a decision-count table before the detailed stock sections: selected, financial/risk exclusions, pattern/timing/other exclusions, specialist-model requirements, unverified financial evidence, unresolved filing/events, insufficient valuation evidence/upside, and analysis errors. Each audited record contributes once to its final outcome; earlier gates can prevent later criteria from being assessed. Coverage, source health and held-company document-collection statuses remain explicit. Price-watch alerts are older tracked baselines, separate from new selections. Emails show at most two source links per held name and shorten long explanations; complete decision reasons and source lists remain in `filing_review.md` and `research_report.json`. The JSON report also retains `decision_summary`. This reporting change does not alter selection rules or resolve a filing hold.

The October 29 focused reviews of [SFM](research_notes/2026-10-29-SFM-funding-and-upside.md) and [BIRK](research_notes/2026-10-29-BIRK-focused-review.md) separate dated funding findings from unproven doubling assumptions. Both remain unresolved research, with calculation inputs in adjacent JSON files. BIRK's review reconciles cash financing outflows and the post-June share redemption; its generic provider cash-flow input is not verified shareholder cash. These notes are dated research findings, not active recovery cases or changes to admission rules.

## Growth recovery shadow research

The daily Actions workflow also runs `--growth-shadow`. This separate exploratory queue covers current Stage 1 price candidates, including companies rejected before ordinary financial analysis. A sorted queue rotates a maximum of 12 companies each UTC day. `DEFERRED_BUDGET` means not assessed, and a changing universe can affect rotation. This adds bounded statement requests using existing public sources; no server or paid API key is required.

Method v1 requires at least 15% same-quarter annual revenue growth, five consecutive quarterly revenues, fresh four-quarter operating and free cash flow, positive cash flow after the additional gross-interest buffer, cash plus 75% of that cash flow covering current debt at least 1.25 times, and annual share growth at most 10%. Missing, stale, misaligned or contradictory required inputs remain unverified; demonstrated threshold failures are `NOT_MATCHED`. These thresholds are exploratory choices, not fitted return or survival probabilities. Share comparisons must be consecutive annual periods with the latest no more than 450 days old. Ordinary specialist financial sectors need their own models.

An `OBSERVE_REVIEW_REQUIRED` record is a request for further research. Negative accounting operating earnings, a negative older FCF year, and long-term price decline do not independently prevent observation in this queue. Ordinary solvency results and core decision reasons remain visible; filing checks and manual holds are retained when present and never cleared. Absent filing coverage remains unresolved. Cash excludes short-term investments; restricted cash, convertible debt, stock compensation, cash-flow classifications, contractual maturities, covenants and a sourced recovery catalyst still require interpretation. No price target, return probability or financial clearance is produced.

`growth_recovery_shadow.json` contains evidence and outcomes; `.md` is the readable queue. `growth_recovery_shadow_history.json` preserves compact first observations per UTC date, ticker, method and core policy, including nonmatches and source errors. Same-day reruns refresh the current report without rewriting the first observations. Deferred names are not silently recorded as failed opportunities. The ledger does not yet calculate subsequent returns; it is separate from the selection paper ledger. Scheduled scans preserve all three files as artifacts and state. Existing emails include collection counts when otherwise generated; shadow observations alone do not trigger mail.

Production selections, risk exclusions, recovery cases and paper entries are unchanged by shadow results. A failed optional collection appears as `FAILED`; it does not upgrade evidence or clear holds. The dated provider snapshots are prospective observations, not a historical backtest. Before using this route for selections, validate a fixed definition against failed and delisted recoveries as well as winners, keep a separate validation period, and assess benchmark-relative outcomes and adverse paths. Personal portfolio records are not included in repository fixtures or research files.

For a bounded local subset without email or selection paper entries:

```sh
python scanner_entry.py --tickers AAA,BBB --growth-shadow --no-email --no-paper --output-dir shadow-output
```

Shadow email summaries now name observations and show their core rejection/hold reasons, rather than reporting only a count. They remain separate from selections. Disclosure follow-up also covers SANM, WDC, NOW, TTD and ALB. TTD's issuer-announced results checkpoint is November 9, 2026; WDC's November 16 conversion/redemption is a transaction checkpoint, not a claimed periodic-report date. Other new watch dates are left unknown rather than inferred from last year's calendar. ALB has a sourced review hold for March 2027 mandatory preferred conversion and cash-flow normalization; improving commodity prices do not clear dilution. See the dated [October 31 review](research_notes/2026-10-31-recovery-review.md) for findings and explicit limits; no cases were admitted by that review.
