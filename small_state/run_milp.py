"""
Run the small-state model of Section 5.3 on PetitMac, SS-1 or SS-2 and write the trails.

Usage (from any directory):
    python run_milp.py DESIGN [--measure all|open|collision|authors] [--lin] [--rounds R]
                              [--threads T] [--no-implied] [--outdir DIR] [--no-pdf]

DESIGN: PetitMac (one-matrix form, designs/PetitMac_W.json then PetitMac_N.json; Table 4), PetitMac-Alg2 (the two
rounds of Algorithm 2, designs/PetitMac_Alg2_W.json then PetitMac_Alg2_N.json), SS-1 (W223 then N0) or SS-2 (W223 then
N25); in each 16-byte message block the message-active round comes first.

R (default 20) counts the rounds after the first message difference: the model has R + 1 rounds, and the first
message difference enters after the AES call of the first one (the authors' rho = R). Measures:
  open       open trail, no end condition; the first message difference in the message-active round, with an
             active byte in column 0 of that block (lossless: rotating every word by one column commutes with
             ShiftRows, MixColumns and the XORs)
  collision  full collision: state and accumulator differences zero after the last round
  authors    the measure of Bariant et al. used for the ranking: byte 0 of the first message block active, the
             accumulator and the last message block zero at the end, the state free
  all        open and collision (default)
--lin adds the linear-incompatibility constraints (Table 4 has them). The implied relations are on (Table 4);
--no-implied turns them off. No time limit. Trails (.txt, .tex and, with lualatex or pdflatex, .pdf) go to
DESIGN/rerun/ next to this script, or --outdir.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "code"))
import config                                                   # noqa: E402
from gurobipy import GRB                                        # noqa: E402
from small_model import (Gen, round_spec_from_json, tile_round_specs, trail_solve, strict_solve,   # noqa: E402
                         NO_COLLISION, AuthorsModel)

DESIGNS = {"PetitMac": ("PetitMac_W", "PetitMac_N"), "PetitMac-Alg2": ("PetitMac_Alg2_W", "PetitMac_Alg2_N"),
           "SS-1": ("W223", "N0"), "SS-2": ("W223", "N25")}


def load(design):
    return [round_spec_from_json(json.load(open(os.path.join(HERE, "designs", f"{n}.json")))["round_spec"])
            for n in DESIGNS[design]]


def compile_pdfs(outdir):
    eng = shutil.which("lualatex") or shutil.which("pdflatex")
    if not eng:
        return
    for f in sorted(os.listdir(outdir)):
        if f.endswith(".tex") and not os.path.exists(os.path.join(outdir, f[:-4] + ".pdf")):
            subprocess.run([eng, "-interaction=nonstopmode", f], cwd=outdir, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=900)
    for f in os.listdir(outdir):
        if f.endswith((".aux", ".log")) and not f.startswith(("gurobi", "model")):
            os.remove(os.path.join(outdir, f))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("design", choices=sorted(DESIGNS))
    ap.add_argument("--measure", choices=["all", "open", "collision", "authors"], default="all")
    ap.add_argument("--lin", action="store_true", help="add linear-incompatibility constraints")
    ap.add_argument("--rounds", type=int, default=20, help="rounds after the first message difference (default 20)")
    ap.add_argument("--threads", type=int, default=4, help="Gurobi threads (default 4)")
    ap.add_argument("--no-implied", action="store_true", help="without the implied relations")
    ap.add_argument("--outdir", help="output folder (default: DESIGN/rerun next to this script)")
    ap.add_argument("--no-pdf", action="store_true")
    a = ap.parse_args()

    config.GurobiTrailOutputLogPrinting = False
    config.ImpliedRelations = not a.no_implied
    rs, gen, steps = load(a.design), Gen(1, 1, 5), a.rounds + 1
    outdir = os.path.abspath(a.outdir or os.path.join(HERE, a.design, "rerun"))
    os.makedirs(outdir, exist_ok=True)
    tag = f"{a.design}_W{a.rounds}" + ("_lin" if a.lin else "")
    print(f"{a.design}: {a.rounds} rounds after the first message difference; linear incompatibility "
          f"{'on' if a.lin else 'off'}; implied relations {'on' if config.ImpliedRelations else 'off'}; "
          f"trails to {outdir}", flush=True)
    for measure in (["open", "collision"] if a.measure == "all" else [a.measure]):
        t0 = time.time()
        if measure == "open":
            v, _, b = trail_solve(gen, rs, steps, a.threads, linear_incompatibility=a.lin, output_dir=outdir,
                                  file_prefix=f"{tag}_open", write_trail_files=True, keep_best=True)
            b.dispose()
        elif measure == "collision":
            v, b = strict_solve(gen, rs, steps, a.threads, linear_incompatibility=a.lin, output_dir=outdir,
                                file_prefix=f"{tag}_collision", write_trail_files=True)
            b.dispose()
            v = "no collision" if v == NO_COLLISION else v
        else:
            b = AuthorsModel(gen.build_cipher_from_round_specs(tile_round_specs(rs, steps)), active_input="messages",
                             zero_output=False, linear_incompatibility=a.lin)
            res = b.build_and_solve(output_dir=outdir, file_prefix=f"{tag}_authors", num_threads=a.threads,
                                    write_trail_files=True)
            v = int(round(res["objective"])) if res["status"] == GRB.OPTIMAL else f"status {res['status']}"
            b.dispose()
        print(f"  {measure}: {v} active S-boxes ({time.time() - t0:.0f} s)", flush=True)
    if not a.no_pdf:
        compile_pdfs(outdir)


if __name__ == "__main__":
    main()
