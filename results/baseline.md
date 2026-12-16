Meko mode: **mock** · tokenizer: approx (regex word pieces) · latency = median of 3 runs · generated 2026-12-16 21:26

| Case | Strategy | Tokens | Context latency (ms) | Completeness | Policy leaks | Stale values unflagged |
|---|---|---:|---:|---:|---:|---:|
| SYN-P001 | Full prompt | 3,255 | 0.67 | 10/10 | 2 | 3 |
| SYN-P001 | Meko slices | 874 | 10.32 | 10/10 | 0 | 0 |
| SYN-P002 | Full prompt | 2,776 | 0.54 | 6/6 | 5 | 0 |
| SYN-P002 | Meko slices | 675 | 8.21 | 6/6 | 0 | 0 |
| SYN-P003 | Full prompt | 2,694 | 0.56 | 6/6 | 2 | 0 |
| SYN-P003 | Meko slices | 458 | 6.06 | 6/6 | 0 | 0 |
| SYN-P004 | Full prompt | 2,710 | 0.35 | 6/6 | 4 | 0 |
| SYN-P004 | Meko slices | 481 | 5.18 | 6/6 | 0 | 0 |
| SYN-P005 | Full prompt | 2,900 | 0.56 | 7/7 | 6 | 2 |
| SYN-P005 | Meko slices | 560 | 10.76 | 7/7 | 0 | 0 |
| **All 5** | **Full prompt** | **14,335** | **2.68** | **100%** | **19** | **5** |
| **All 5** | **Meko slices** | **3,048** | **40.53** | **100%** | **0** | **0** |

Token reduction with Meko slices: **79%**.
