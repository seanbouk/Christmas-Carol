| scheme | quads | vertices | mean err | 95th pct | 99th pct | max | area > 1 step |
|---|---|---|---|---|---|---|---|
| uniform 0.4 (current) | 827 | 1563 | 0.07 | 0.32 | 1.04 | 11.84 | 1.1% |
| uniform 0.6 | 420 | 983 | 0.11 | 0.51 | 1.36 | 13.08 | 1.8% |
| uniform 0.8 | 270 | 739 | 0.18 | 0.76 | 1.75 | 13.82 | 3.1% |
| uniform 1.2 | 195 | 611 | 0.27 | 1.17 | 2.22 | 13.82 | 6.6% |
| adaptive tol 0.5 | 1292 | 2229 | 0.05 | 0.22 | 0.79 | 11.00 | 0.7% |
| adaptive tol 1.0 | 942 | 1790 | 0.07 | 0.32 | 0.82 | 11.00 | 0.7% |
| adaptive tol 1.5 | 770 | 1556 | 0.09 | 0.44 | 0.95 | 11.00 | 0.9% |
| adaptive tol 2.0 | 634 | 1356 | 0.12 | 0.55 | 1.19 | 11.00 | 1.6% |
| adaptive tol 1.0, min 0.4 | 460 | 1045 | 0.11 | 0.47 | 1.25 | 13.08 | 1.5% |
| adaptive tol 1.0, max 3.0 | 941 | 1788 | 0.07 | 0.32 | 0.82 | 11.00 | 0.7% |
| adaptive p90 tol 1.0 | 533 | 1193 | 0.13 | 0.57 | 1.24 | 13.08 | 1.7% |
| adaptive p90 tol 2.0 | 328 | 862 | 0.20 | 0.87 | 1.69 | 13.82 | 3.9% |
| adaptive p75 tol 1.0 | 352 | 899 | 0.18 | 0.80 | 1.63 | 13.82 | 3.3% |
| adaptive p90 tol 1.0, min 0.4 | 333 | 857 | 0.15 | 0.67 | 1.49 | 13.08 | 2.3% |
| zoned A (ceil 1.6, walls+floor 0.8, furniture 0.5) | 291 | 793 | 0.23 | 1.03 | 2.23 | 13.08 | 5.2% |
| zoned B (ceil 2.0, walls 1.2, floor 0.8, furniture 0.6) | 236 | 696 | 0.36 | 1.63 | 3.64 | 13.08 | 9.2% |

Cupboard pulled 8 cm off the wall:

| scheme | quads | vertices | mean | 95th | max |
|---|---|---|---|---|---|
| uniform 0.4 (current) | 850 | 1589 | 0.07 | 0.34 | 11.73 |
| adaptive tol 1.0 | 1021 | 1888 | 0.07 | 0.31 | 10.90 |
| adaptive p90 tol 1.0 | 563 | 1237 | 0.13 | 0.58 | 12.97 |

Errors are in on-screen 5-bit steps (0.5 = the x2/VDP2 half-step). 57 candle positions, worst case per quad over all of them.
