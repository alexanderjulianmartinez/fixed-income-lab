# Data sources, access and licensing

Fixed Income Lab is released as **source code only**. The repository contains no third-party market data: each
user downloads data from the providers directly, into a local SQLite database that stays out of version control
(`data/`, `reports/` and `exports/` are gitignored).

The open-source license covers the code and documentation in this repository. **It grants no rights in third-party
data.** Data retrieved with the tool remains subject to each provider's terms, and you are responsible for using it
accordingly. This page summarizes the terms as published when it was written (December 2026). It is not legal
advice: read each provider's current terms before relying on them, especially for any redistribution or commercial
use.

## Summary

| Source | What the tool uses | Access | Key needed | Redistribute raw data? | In this repository |
|---|---|---|---|---|---|
| US Treasury | Daily par yield curve rates (nominal and real) | Public CSV download from home.treasury.gov | No | US government work, generally public domain (17 U.S.C. § 105); attribution appreciated | Small verbatim excerpts as parser fixtures |
| FRED (St. Louis Fed): Treasury and TIPS series (H.15) | DGS*, DFII* | FRED API (key) or the public `fredgraph.csv` download | Optional (recommended) | Public-domain series may be reused with attribution to the source and FRED | None (tests use synthetic FRED-layout data) |
| FRED: ICE BofA indices | OAS, effective yields, total-return indexes | As above | Optional | **No.** Internal use only | None (tests use synthetic data) |
| FRED: Moody's yields | DAAA, DBAA, and FRED's AAA10Y and BAA10Y | As above | Optional | **No.** May not be reproduced or redistributed | None (tests use synthetic data) |
| Manual entry | Cash rates, money market fund yields, fund observations, CSV imports | You type or import published values | n/a | Depends on where you read them | None |
| Demo database | Every page, screenshots, the committed study guide | Generated locally by `fixed-income-lab demo` | n/a | Synthetic; yours to share | Generator code only |

## US Treasury

- **Owner:** US Department of the Treasury.
- **Access:** `https://home.treasury.gov/resource-center/data-chart-center/interest-rates/` CSV downloads (Daily
  Treasury Par Yield Curve Rates, Daily Treasury Par Real Yield Curve Rates). A backfill downloads two full-history
  files; a refresh downloads the current year's file. No key.
- **Terms:** Treasury's site policies page does not state a specific reuse license or attribution requirement. Works
  of the US federal government are generally not subject to copyright in the United States (17 U.S.C. § 105).
  Cite "US Department of the Treasury" as the source.
- **Repository:** `tests/fixtures/treasury_*_excerpt.csv` are a few verbatim rows used to test parsing, including
  blank cells. Owner: US Treasury; basis: 17 U.S.C. § 105. These are the only real data in the repository.
- **Screenshots and docs:** may show Treasury data with attribution. The committed screenshots use synthetic data
  anyway.

## FRED (Federal Reserve Bank of St. Louis)

- **Owner:** FRED is a service of the Federal Reserve Bank of St. Louis. Each series is owned by its original
  source: Treasury and TIPS yields come from the Board of Governors (H.15) and are public domain. ICE BofA and
  Moody's series are copyrighted by ICE Data Indices and Moody's.
- **Access:** with `FRED_API_KEY` set, the tool uses the FRED API (`api.stlouisfed.org/fred/series/observations`).
  Without a key it falls back to the public `fredgraph.csv` download link. One series per request, paced
  (`request_pause_seconds`); refusals (HTTP 403/429) are recorded and left to the next scheduled refresh, never
  retried in a loop.
- **Terms ([legal](https://fred.stlouisfed.org/legal/),
  [API terms](https://fred.stlouisfed.org/docs/api/terms_of_use.html)):**
  - Public-domain series may be used "without permission, provided you do not engage in any prohibited use". Mention
    FRED as the service you retrieved them from, and preferably use the citation in each series' notes.
  - Copyrighted series ("These series are under copyright by a third party") need the copyright holder's permission
    for uses beyond what that holder allows, plus attribution.
  - The terms prohibit excessive or disruptive automated access, storing or caching FRED content beyond what the
    terms allow, and redistributing third parties' proprietary data. The FRED API terms add that "Data series
    available through the FRED® API, may be owned by third parties and subject to copyright restrictions".
  - Applications using the API must show: *This product uses the FRED® API but is not endorsed or certified by the
    Federal Reserve Bank of St. Louis.* (shown in the README and `NOTICE`).
- **Recommendation:** register a free API key and put it in `.env` (`FRED_API_KEY`). The API is FRED's documented
  programmatic interface and the preferred access method. Without a key, the tool falls back to FRED's public
  `fredgraph.csv` download link, one series per request, paced. This fallback is **best effort**: FRED has answered
  bursts of keyless requests with HTTP 403, and the tool records such refusals and leaves them to the next scheduled
  refresh instead of retrying or working around them.

### ICE BofA indices (via FRED)

- FRED's notes for these series say the data are "provided for your internal use only and you are not authorized or
  permitted to publish, distribute or otherwise furnish" them to any third party. Since April 2026 FRED serves only
  the latest ~3 years.
- The tool stores what you download locally and never deletes it, so history accumulates in your own database. It
  never invents or backfills ICE history beyond what FRED serves.
- **Never commit or publish** ICE values, including in screenshots, reports, exports or documentation. The credit
  export carries a licensing notice. `study --omit-licensed` leaves out values labelled as ICE BofA.

### Moody's yields (via FRED)

- FRED's notes say Moody's data "may not be copied or otherwise reproduced, repackaged, further transmitted ... or
  stored for subsequent use for any such purpose" without permission. Treat them like ICE data: local research only.
  Do not publish them.
- AAA10Y and BAA10Y are FRED's differences between Moody's yields and the 10-year Treasury, so the same restriction
  applies.

## Fund data

This distribution has **no automated fund-issuer source**. Fund issuers' website terms generally restrict automated
access and reuse. BlackRock's, for example, limit content to "personal, non-commercial use" and prohibit using "any
robot, spider ... or other automatic device" to copy the site, and State Street's prohibit reproduction without written
consent. An adapter that is merely switched off by default would not resolve that, so none is included.

Fund research works from data you record yourself:

- `fixed-income-lab funds observe TICKER FIELD VALUE --as-of DATE --source-ref "..." --verification ...` (or the
  form on each fund page) records one published figure with its source and verification status.
- `funds import-prices` and `funds import-distributions` import CSV files you are entitled to use. A total-return
  series is built from prices and distributions only when both exist.

Respect the terms of the pages you read figures from. Do not share stored issuer data.

## Sources that are not used

Fund issuer and retail-broker pages, Yahoo, Stooq and SEC EDGAR (which asks automated clients for declared contact
details) are not accessed. The tool never bypasses bot protection or access controls.

## Derived statistics, screenshots and documentation

- Statistics derived from public-domain Treasury data may be shared with attribution.
- Statistics derived from ICE BofA or Moody's data (percentiles, z-scores, cycle tables, differentials) are derived
  from licensed data. Keep them inside your own use unless you have permission.
- Fund statistics computed from data you recorded from an issuer fall under that issuer's terms.
- The README screenshots and `docs/study-guide.md` are generated from the **synthetic demo database**, so they
  contain no third-party data. Fund tickers and index names appear only as labels.

## Keeping synthetic data out of research databases

Synthetic data exist in two places only: test fixtures, which are loaded into temporary test databases, and the demo
database, a separate file marked with a `demo_dataset` table. Download and export commands refuse to run against a
demo database, the demo builder refuses to overwrite the configured research database, and every page shows a banner
when a demo database is open.
