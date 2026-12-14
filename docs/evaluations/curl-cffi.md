# Evaluation: curl_cffi as an optional fetcher transport

Date: 2026-12-14. Question: should the HTTP fetcher gain a
TLS-fingerprint-impersonating transport (curl_cffi) beside httpx?

## Method

Same five public URLs (example.com, github.com,
news.ycombinator.com, python.org, Wikipedia), two requests each,
15s timeouts, from the development machine:

- httpx (current transport)
- curl_cffi with Chrome impersonation
- curl_cffi without impersonation (control)

## Results

| Transport | Success | Median latency |
|---|---|---|
| httpx | 8/10 | 0.998s |
| curl_cffi (chrome) | 10/10 | 1.014s |
| curl_cffi (plain) | 8/10 | 0.894s |

Latency is a wash; the difference is success rate on targets that
filter by TLS fingerprint. The control arm (plain curl_cffi)
matching httpx isolates impersonation, not the HTTP stack, as the
active ingredient.

## Decision

Adopt as an optional per-spec transport in a follow-up ticket
(26): the fetcher port gains `transport = "httpx" | "curl_cffi"`
selected by spec caps, returning the identical FetchResult
contract (status, final URL, text, attempts, Retry-After parity),
falling back to httpx on impersonation errors. Default stays
httpx; impersonation is opt-in per spec because some targets
prefer an honest client and fingerprint mismatch can itself look
suspicious.
