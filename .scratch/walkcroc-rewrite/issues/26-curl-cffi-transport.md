# 26: curl_cffi fetcher transport

**What to build:** The fetcher port gains an optional curl_cffi transport selected per spec caps (`transport = "curl_cffi"`), returning the identical FetchResult contract as httpx (status, final URL, text, truncation, attempts, Retry-After backoff parity). Impersonation target is configurable per spec with a Chrome default; impersonation or transport errors fall back to httpx for that request and are counted in slice metrics. Default transport remains httpx everywhere.

**Blocked by:** 25

**Status:** done

- [x] Fetcher returns identical FetchResult shapes on both transports against the fixture corpus
- [x] Per-spec transport selection honoured by http quanta; fallback counted, never silent
- [x] Acceptance harness and fetcher suites green on both transports
