Meko mode: **live** · tokenizer: tiktoken cl100k_base · latency = median of 3 runs · generated 2026-12-16 21:55

| Case | Strategy | Tokens | Context latency (ms) | Completeness | Policy leaks | Stale values unflagged |
|---|---|---:|---:|---:|---:|---:|
| SYN-P001 | Full prompt | 3,601 | 0.23 | 10/10 | 2 | 3 |
| SYN-P001 | Meko slices | 1,055 | 3750.57 | 10/10 | 0 | 0 |
| SYN-P002 | Full prompt | 3,057 | 0.29 | 6/6 | 5 | 0 |
| SYN-P002 | Meko slices | 588 | 2559.29 | 6/6 | 0 | 0 |
| SYN-P003 | Full prompt | 2,985 | 0.42 | 6/6 | 2 | 0 |
| SYN-P003 | Meko slices | 611 | 2424.99 | 6/6 | 0 | 0 |
| SYN-P004 | Full prompt | 2,982 | 0.22 | 6/6 | 4 | 0 |
| SYN-P004 | Meko slices | 552 | 2543.82 | 6/6 | 0 | 0 |
| SYN-P005 | Full prompt | 3,190 | 0.5 | 7/7 | 6 | 2 |
| SYN-P005 | Meko slices | 799 | 2493.35 | 7/7 | 0 | 0 |
| **All 5** | **Full prompt** | **15,815** | **1.66** | **100%** | **19** | **5** |
| **All 5** | **Meko slices** | **3,605** | **13772.02** | **100%** | **0** | **0** |

Token reduction with Meko slices: **77%**.
