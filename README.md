# Artifact for the ToSC submission

Cipher descriptions, trails and code to verify the security values and the speed measurements of the designs in the
paper.

| Folder | Paper | Contents |
|---|---|---|
| `metaheuristics/` | Table 3 | the 13 designs for the parameter sets of Jean and Nikolić and of Nikolić, with `run_milp.py` to run the MILP models on any of them (see its README) |
| `large_state/` | Table 1, Appendix B | LS-1: cipher description, trails, exact values without and with linear incompatibility (see its README) |
| `large_state/benchmarking/` | Table 2, Appendix A | LS-1 against the authors' reference implementation of LeMac, in the mode of LeMac |
| `combining_rounds/` | Remark 2 | the four-round design whose cycle (15) beats each of its rounds repeated (6, 13, 7, 11), with `run_remark2.py` and the trails |
| `small_state/` | Table 4, Appendix B | SS-1, SS-2 and PetitMac: rounds, the small-state model with the implied relations, `run_milp.py`, values (see its README) |
| `small_state/benchmarking/` | Table 5 | SS-1 and SS-2 against the authors' reference implementation of PetitMac, in the mode of PetitMac |

Requirements: Python 3 with `numpy` and `gurobipy` (and a Gurobi licence) for the MILP models; `pdflatex` or
`lualatex` for the trail PDFs; Linux on x86-64 with AES-NI and gcc for the benchmarks.
