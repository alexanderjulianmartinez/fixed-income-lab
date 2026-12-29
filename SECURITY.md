# Security policy

## Supported versions

Only the latest release on `main` receives fixes.

## Reporting a vulnerability

Please report security issues privately through GitHub's
[private vulnerability reporting](https://github.com/alexanderjulianmartinez/fixed-income-lab/security/advisories/new)
rather than in a public issue. Include the affected version or commit, steps to reproduce and the impact you expect.
You should receive an acknowledgement within a week. This is a volunteer-maintained project, so fix timelines vary.

## Security model

Fixed Income Lab is a **single-user application that runs on your own machine**:

- The web app has **no authentication**. It binds to `127.0.0.1` by default, rejects requests whose Host header is not
  local (DNS rebinding) and non-GET requests from a foreign Origin (cross-site form posts). Binding to another address
  prints a warning. Do not expose it to a network or the internet.
- It holds no brokerage, bank or account credentials and has no code that moves money or places orders.
- The only secret it uses is an optional `FRED_API_KEY`, read from the environment or a gitignored `.env`. The key is
  stripped from request URLs before they are stored as provenance.
- Outbound requests go only to the configured public data sources, with timeouts and no automatic retry loops.
- SQL uses parameters for all values; dynamic identifiers come only from internal constants.
- Reports are rendered from Markdown without raw HTML or unsafe link schemes.

## Your data

Your database (`data/`), reports, exports and local configuration (`config/*.local.toml`, `.env`) are gitignored.
They may contain personal financial details (balances, tax rates) and licensed third-party data. Do not commit or
share them, and do not attach them to issues.

In scope: code execution, injection, cross-site attacks against the local app, credential leakage, and anything that
causes data to be sent somewhere other than the configured sources. Out of scope: attacks that require an already
compromised machine, or running the web app on a public network contrary to this policy.
