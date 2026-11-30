# Combining rounds (Remark 2)

A cycle of four different rounds can reach a higher bound than each of its rounds repeated alone. The design has
(s, m, r, w) = (5, 1, 3, 3) and the four rounds A, B, C, D (`remark2_s5_m1_r3_w3_cipher.txt`, format:
`../metaheuristics/README.md`); it was found by the genetic algorithm for this parameter set.

Open trails over 8 rounds, without linear incompatibility, with the first message difference in the first round:

| Design | Open trail over 8 rounds | Trail |
|---|---|---|
| A repeated | 6 | `trails/single_A_W8_open_trail.*` |
| B repeated | 13 | `trails/single_B_W8_open_trail.*` |
| C repeated | 7 | `trails/single_C_W8_open_trail.*` |
| D repeated | 11 | `trails/single_D_W8_open_trail.*` |
| A B C D, started at A | 24 | `trails/cycle_start1_ABCD_W8_open_trail.*` |
| A B C D, started at B | 28 | `trails/cycle_start2_BCDA_W8_open_trail.*` |
| A B C D, started at C | 15 | `trails/cycle_start3_CDAB_W8_open_trail.*` |
| A B C D, started at D | 20 | `trails/cycle_start4_DABC_W8_open_trail.*` |

The bound of the cycle (Definition 4) is the minimum over its four starts, 15, above the best round alone, 13.

## Usage

    python run_remark2.py [--rounds N] [--threads T] [--outdir DIR] [--no-pdf]

It computes the eight values above (a few seconds each) and writes the trails to `rerun/` (or `--outdir`). It uses the
model and solver of `../metaheuristics/run_milp.py`. Requirements: Python 3 with numpy and gurobipy (and a Gurobi
licence); lualatex or pdflatex for the PDFs.
