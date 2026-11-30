# Small-state designs SS-1 and SS-2 (Table 4, Table 5, Appendix B)

SS-1 and SS-2 have the parameters of PetitMac: (s, m, r, w) = (1, 1, 5, 1), period 2 with µ = (1, 0), rate 2. Each
16-byte message block goes through the message-active round first, then the message-free round. Both designs use the
same message-active round, W223; SS-1 uses the message-free round N0, SS-2 the message-free round N25.

## Layout

```
small_state/
  run_milp.py              run the small-state model on PetitMac, PetitMac-Alg2, SS-1 or SS-2 (see Usage)
  code/                    the model (see Model)
  designs/
    W223.json, N0.json, N25.json            the rounds of SS-1 and SS-2
    PetitMac_W.json, PetitMac_N.json        PetitMac in the one-matrix form used for Table 4 (see PetitMac)
    PetitMac_Alg2_W.json, PetitMac_Alg2_N.json   PetitMac as the two rounds of Algorithm 2 (Section 3.1)
    (transition matrix: 6 x 6, rows V, R'_0..R'_4; columns M, R_0..R_4)
  SS-2/SS-2_W20_lin_trail.*                 the collision of SS-2 over 20 rounds with linear incompatibility (27)
  benchmarking/            speed of SS-1 and SS-2 against PetitMac in the mode of PetitMac (Table 5; see its README)
```

## The rounds

In all three rounds L = (1) and a = (1), and the accumulator update is the companion matrix of x^5 + x^2 + 1:
R' = (R_4, R_0, R_1 + R_4, R_2, R_3), plus the message where the round has it.

| Round | Injected value V | New accumulator R' |
|---|---|---|
| W223 (message-active, SS-1 and SS-2) | M + R_4 | (R_4, R_0, R_1 + R_4 + M, R_2, R_3) |
| N0 (message-free, SS-1) | R_1 + R_4 | (R_4, R_0, R_1 + R_4, R_2, R_3) |
| N25 (message-free, SS-2) | R_0 + R_1 + R_2 | (R_4, R_0, R_1 + R_4, R_2, R_3) |

The same rounds in the layout of Appendix B (rows R'_0..R'_4 and V_0; columns R_0..R_4 and M_0):

```
W223                 N0                   N25
0 0 0 0 1 | 0        0 0 0 0 1 | 0        0 0 0 0 1 | 0
1 0 0 0 0 | 0        1 0 0 0 0 | 0        1 0 0 0 0 | 0
0 1 0 0 1 | 1        0 1 0 0 1 | 0        0 1 0 0 1 | 0
0 0 1 0 0 | 0        0 0 1 0 0 | 0        0 0 1 0 0 | 0
0 0 0 1 0 | 0        0 0 0 1 0 | 0        0 0 0 1 0 | 0
---------------      ---------------      ---------------
0 0 0 0 1 | 1        0 1 0 0 1 | 0        1 1 1 0 0 | 0
```

## PetitMac

PetitMac is written with one transition matrix in both rounds, the message column zeroed in the message-free round:
V = µM + R_4 and R' = (R_4, R_3, R_1, R_0, R_1 + R_2 + µM), with µ = 1 in the first round and 0 in the second
(`designs/PetitMac_W.json`, `designs/PetitMac_N.json`). It computes the same function as PetitMac (Algorithm 2 of
Bariant et al.): it is one of the four one-matrix forms of PetitMac in the framework of Bariant et al., up to a
permutation of the accumulator words. The form of Remark 1 of the paper is another of these four. In the model of
Bariant et al. all four give 23 without and 26 with linear incompatibility; the values below are for this form.

## Model

`code/` holds the model that computed Table 4, unchanged: the byte-level truncated model of Bariant et al.
(`code/SecurityMod/gurobiModelBuilder.py`, with their XOR and linear-incompatibility constraints) and the implied
relations of Section 5.3 (`config.ImpliedRelations`, at most 5 words per relation). `code/small_model.py` holds the
round files, the cipher builder and the measures (open trail, collision, the measure of Bariant et al.), as used for
Table 4.

## Usage

```
python run_milp.py {PetitMac,PetitMac-Alg2,SS-1,SS-2} [--measure all|open|collision|authors] [--lin]
                   [--rounds R] [--threads T] [--no-implied] [--outdir DIR] [--no-pdf]
```

For example, `python run_milp.py SS-2 --lin` computes the open trail and the collision of SS-2 over 20 rounds with
linear incompatibility (Table 4). R counts the rounds after the first message difference (default 20). The trails go
to `DESIGN/rerun/`. Requirements: Python 3 with numpy and gurobipy (and a Gurobi licence); lualatex or pdflatex for the
PDFs.

## Values (Table 4)

Over 20 rounds, with linear incompatibility and the implied relations.

| Design | Open trail | Collision | Solve time (1 thread), open / collision |
|---|---|---|---|
| PetitMac | 15 | 26 | about 13 min / 2.6 h |
| SS-1 | 22 | 25 | about 31 min / 6 min |
| SS-2 | 14 | 27 | about 6 min / 20 min |

Without linear incompatibility (Section 5.3), the collision over 20 rounds is 23 for PetitMac in the form above and
24 for PetitMac written as the two rounds of Algorithm 2 (`PetitMac-Alg2`). For `PetitMac-Alg2`, the implied
relations raise this collision from 17 to 24 without and from 20 to 26 with linear incompatibility
(`--no-implied` gives the values without them).

The trail of the SS-2 collision (27) is in `SS-2/`. The other trails were not stored; `run_milp.py` writes them.
