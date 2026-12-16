Meko mode: **mock** · tokenizer: approx (regex word pieces) · latency = median of 3 runs · generated 2026-12-16 21:34

| Case | Strategy | Tokens | Context latency (ms) | Completeness | Policy leaks | Stale values unflagged |
|---|---|---:|---:|---:|---:|---:|
| SYN-P001 | Full prompt | 3,255 | 0.36 | 10/10 | 2 | 3 |
| SYN-P001 | Meko slices | 874 | 10.42 | 10/10 | 0 | 0 |
| SYN-P002 | Full prompt | 2,776 | 0.31 | 6/6 | 5 | 0 |
| SYN-P002 | Meko slices | 675 | 5.71 | 6/6 | 0 | 0 |
| SYN-P003 | Full prompt | 2,694 | 0.35 | 6/6 | 2 | 0 |
| SYN-P003 | Meko slices | 458 | 6.37 | 6/6 | 0 | 0 |
| SYN-P004 | Full prompt | 2,710 | 0.32 | 6/6 | 4 | 0 |
| SYN-P004 | Meko slices | 481 | 5.12 | 6/6 | 0 | 0 |
| SYN-P005 | Full prompt | 2,900 | 0.3 | 7/7 | 6 | 2 |
| SYN-P005 | Meko slices | 560 | 9.67 | 7/7 | 0 | 0 |
| **All 5** | **Full prompt** | **14,335** | **1.64** | **100%** | **19** | **5** |
| **All 5** | **Meko slices** | **3,048** | **37.29** | **100%** | **0** | **0** |

Token reduction with Meko slices: **79%**.
