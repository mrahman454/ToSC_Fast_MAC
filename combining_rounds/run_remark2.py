"""
Remark 2 of the paper: a cycle of four different rounds can reach a higher bound than each of its rounds repeated.

For the design in remark2_s5_m1_r3_w3_cipher.txt (rounds A, B, C, D), computes the open trail over 8 rounds, without
linear incompatibility, of
  - each round repeated alone (A A A ..., B B B ..., ...), and
  - the cycle A B C D started at each of its four rounds (A B C D ..., B C D A ..., ...),
with the first message difference in the first round in every case. The value of the cycle (Definition 4) is the
minimum over its four starts. Same model as ../metaheuristics/run_milp.py (whose solver is used here).

Usage (from any directory): python run_remark2.py [--rounds N] [--threads T] [--outdir DIR] [--no-pdf]
Trails (.txt, .tex and, with a LaTeX engine, .pdf) go to rerun/ next to this script, or --outdir.
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "metaheuristics"))
import run_milp as R                                            # noqa: E402

NAMES = "ABCD"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rounds", type=int, default=8)
    ap.add_argument("--threads", type=int, default=1)
    ap.add_argument("--outdir")
    ap.add_argument("--no-pdf", action="store_true")
    a = ap.parse_args()
    desc = R.read_cipher_file(os.path.join(HERE, "remark2_s5_m1_r3_w3_cipher.txt"))
    outdir = os.path.abspath(a.outdir or os.path.join(HERE, "rerun"))
    tmpdir = os.path.join(outdir, "gurobi")
    os.makedirs(tmpdir, exist_ok=True)
    N = a.rounds
    print(f"open trails over {N} rounds, without linear incompatibility; trails to {outdir}", flush=True)
    singles = []
    for k in range(4):
        one = dict(desc, base=[desc["base"][k]])                  # round k repeated (period 1)
        b, v, dt = R.solve(one, N, 0, "open", False, a.threads, tmpdir, first_period=1)
        singles.append(v)
        R.save(b, os.path.join(outdir, f"single_{NAMES[k]}_W{N}_open_trail"), not a.no_pdf)
        print(f"  round {NAMES[k]} repeated: {v} ({dt:.0f} s)", flush=True)
    starts = []
    for k in range(4):
        b, v, dt = R.solve(desc, N, k, "open", False, a.threads, tmpdir, first_period=1)
        starts.append(v)
        order = "".join(NAMES[(k + i) % 4] for i in range(4))
        R.save(b, os.path.join(outdir, f"cycle_start{k + 1}_{order}_W{N}_open_trail"), not a.no_pdf)
        print(f"  cycle started at {NAMES[k]} ({order} ...): {v} ({dt:.0f} s)", flush=True)
    print(f"=> rounds alone {singles} (best {max(singles)}); cycle {starts}, minimum over the starts {min(starts)}",
          flush=True)
    R.shutil.rmtree(tmpdir, ignore_errors=True)


if __name__ == "__main__":
    main()
