# End-to-End Latency Summary

Warm-up 5, measured 30 iterations, timer `time.perf_counter`.
Scope: client encode + encrypt, JSON/Base64 over HTTP (localhost), server evaluation + SQLite write, client decrypt + decode.
P95 uses the nearest-rank method: the value at position ceil(0.95 n) of the sorted samples (1-based).

Environment: cpu=11th Gen Intel(R) Core(TM) i3-1115G4 @ 3.00GHz, logical_cores=4, os=Linux 6.18.60-1-lts, python=3.11.18, tenseal=0.3.18

| Profile | Operation | Median (ms) | P95 (ms) | Min (ms) | Max (ms) |
| :--- | :--- | ---: | ---: | ---: | ---: |
| compact | topup | 28.59 | 30.43 | 24.46 | 30.84 |
| compact | transact | 47.75 | 56.72 | 46.12 | 56.87 |
| compact | simd_quote_2 | 29.35 | 31.76 | 28.82 | 32.13 |
| compact | simd_quote_8 | 29.25 | 30.51 | 28.81 | 32.76 |
| standard | topup | 94.15 | 109.06 | 90.99 | 115.80 |
| standard | transact | 189.46 | 207.75 | 175.88 | 230.08 |
| standard | simd_quote_2 | 101.40 | 106.44 | 99.73 | 111.24 |
| standard | simd_quote_8 | 109.31 | 115.74 | 100.99 | 120.82 |
