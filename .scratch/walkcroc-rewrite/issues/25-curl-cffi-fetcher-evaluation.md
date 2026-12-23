# 25: curl_cffi impersonation evaluation for the HTTP fetcher

**What to build:** Evaluate curl_cffi (TLS/HTTP2 fingerprint impersonation) behind the existing fetcher port as an alternative transport to httpx: same FetchResult contract (status, final URL, text, attempts, Retry-After handling), measured on fixture plus real hard targets for success rate and latency, including proxy behaviour. If it wins, the fetcher gains it as a selectable transport per spec; if not, the evaluation report records why httpx stays. No behaviour change lands without the benchmark evidence.

**Blocked by:** 14

**Status:** done

- [x] Benchmark compares httpx vs curl_cffi on identical URL sets (success, latency, header fidelity)
- [x] Report records the decision and, if adopted, the transport config surface (per-spec impersonation target)
- [x] Fetcher contract tests green on whichever transport is chosen
