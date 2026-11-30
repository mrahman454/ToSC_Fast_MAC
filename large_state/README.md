# Large-state design LS-1 (Table 1, Table 2, Appendix B)

LS-1 has (s, m, r, w) = (8, 4, 5, 8) and period 1: one round repeated, the rate of LeMac (two AES rounds per 16-byte
message block). Its exact value with linear incompatibility is 26, as for LeMac.

## Layout

```
large_state/
  run_milp.py              run the MILP models on LS-1 (see Usage)
  designs.tsv              exact values without / with linear incompatibility, and the N for each
  LS-1/
    LS-1_cipher.txt                    cipher description (format: ../metaheuristics/README.md)
    LS-1_W<k>_trail.*                  full collision over k rounds, without linear incompatibility
    LS-1_W<k>_open_trail.*             open-end trail over k rounds, without linear incompatibility
    LS-1_W<k>_lin_trail.*              full collision over k rounds, with linear incompatibility
    LS-1_W<k>_lin_open_trail.*         open-end trail over k rounds, with linear incompatibility
    rerun/                             created by run_milp.py
  benchmarking/            speed of LS-1 against LeMac in the mode of LeMac (Table 2; see its README)
```

`.txt` is the trail byte by byte, `.tex` the TikZ figure, `.pdf` the compiled figure.

## Usage

```
python run_milp.py LS-1 [--measure all|collision|open] [--rounds N] [--lin]
                        [--threads T] [--outdir DIR] [--no-pdf]
```

`run_milp.py` is the program of `../metaheuristics/` (same model and options, see `../metaheuristics/README.md`),
looking up the design and its default N in this folder. `python run_milp.py LS-1` solves the full collision and the
open-end trail over N = 11 rounds without linear incompatibility (a few minutes); `--lin` adds the
linear-incompatibility constraints and uses N = 20 (the open-end trail took about 17 hours with `--threads 48`). The
value is exact when the two agree over the same N.

## Values

The model: byte-level truncated differences, zero initial state and accumulator, first message difference in the
first round (period 1), full collision = state and accumulator differences zero after the last round (details:
`../metaheuristics/README.md`, section Model).

| Linear incompatibility | Open-end trail (lower bound) | Full collision (upper bound) | Exact | Shortest collision |
|---|---|---|---|---|
| off | 19 (11 rounds) | 19 (5 rounds; also over 6 and 11 rounds) | **19** | 5 rounds |
| on | 26 (20 rounds; 20 over 11 rounds) | 26 (6 rounds; 26 at every length from 6 to 9; 31 over 5, 33 over 4, 56 over 3, none over 2) | **26** | 6 rounds |

With linear incompatibility, the collision over 6 rounds followed by rounds without difference is a collision over
20 rounds, so the collision and the open-end trail over 20 rounds are both 26. The open-end trail over 11 rounds (20)
is too short to show it, so N = 20 here.

Trails in `LS-1/`:

- without linear incompatibility: collisions over 3 (48), 4 (22), 5 and 6 rounds (19 each); open-end trail over 11
  rounds (19);
- with linear incompatibility: collisions over 3 (56), 4 (33), 5 (31) and 6 to 9 rounds (26 each); open-end trails
  over 11 (20) and 20 rounds (26).
