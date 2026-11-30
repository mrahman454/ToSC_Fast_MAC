# Small-state designs SS-1 and SS-2 (Table 4, Table 5, Appendix B)

SS-1 and SS-2 have the parameters of PetitMac: (s, m, r, w) = (1, 1, 5, 1), period 2 with µ = (1, 0), rate 2. Each
16-byte message block goes through the message-active round first, then the message-free round. Both designs use the
same message-active round, W223; SS-1 uses the message-free round N0, SS-2 the message-free round N25.

## Layout

```
small_state/
  designs/
    W223.json, N0.json, N25.json     the three rounds (transition matrix: 6 x 6, rows V, R'_0..R'_4;
                                     columns M, R_0..R_4)
  benchmarking/                      speed of SS-1 and SS-2 against PetitMac in the mode of PetitMac (Table 5;
                                     see its README)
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

## Values (Table 4)

Over 20 rounds, with linear incompatibility and the implied relations of Section 5.3; PetitMac in the form of
Remark 1.

| Design | Open trail | Collision |
|---|---|---|
| PetitMac | 15 | 26 |
| SS-1 | 22 | 25 |
| SS-2 | 14 | 27 |

The model code and trails behind these values are to be added to this folder.
