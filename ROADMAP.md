# Roadmap

Fixed Income Lab is research software maintained in spare time. This roadmap describes direction, not commitments or
dates. The priority is reliability and clarity over new data sources.

## Near term: hardening (0.6.x)

- Confirm CI on Linux and macOS and fix any platform differences.
- Broaden calculation tests with published worked examples (Treasury bill auction results, textbook bond examples).
- Improve error messages for missing data and source refusals.
- Freshness rules that understand monthly and lagged publications.
- Documentation: more worked examples in the study guide; a glossary.

## Medium term: research depth (0.7–0.9)

- Treasury auction results as a public data source (bill and note auction yields and discount rates).
- Early-sale estimates for ladder rungs, with explicit assumptions.
- Better manual-entry workflows for money market fund yields and fund tax disclosures.
- Daily fund history where a source permits it.
- Optional export of research observations to CSV.

## Considered, not planned

- Individual corporate bond screening or security-level prices (requires data that is rarely free to redistribute).
- Default-probability models, CDS, structured or private credit.
- Portfolio optimization or automated allocation.

## Out of scope permanently

- Brokerage, bank or TreasuryDirect integrations; trading or order staging.
- Buy or sell recommendations, rankings by yield, or LLM-generated advice.
- Scraping sites that refuse automated access, or redistributing licensed data.
- Hosted multi-user service.

A 1.0 release would require a stable export contract, a period of real-world use without calculation corrections,
and documentation reviewed by someone other than the original author.
