"""The small-state model of the paper (Section 5.3): round specifications, the cipher builder and the three measures.

Copied unchanged from the code that computed the values of Table 4 (only collected into one module):
  round_spec_from_json, tile_round_specs   round files and their tiling over the rounds of a window
  Gen.build_cipher_from_round_specs        assembles the Cipher from a list of rounds
  StrictBuilder, strict_solve              full collision: state AND accumulator zero after the last round
  TrailBuilder, trail_solve                open trail: no end condition; first message difference in the first
                                           round, active byte in column 0 of that message block (lossless)
  AuthorsModel                             the measure of Bariant et al. (Sect. 5.2 and 6.1), used for the ranking
The model itself (byte-level truncated model, XOR and linear-incompatibility constraints as in the authors' MILP,
implied relations when config.ImpliedRelations is True) is SecurityMod/gurobiModelBuilder.py.
"""
import math
from typing import List, Optional

import numpy as np
import gurobipy as gp
from gurobipy import GRB

from CipherMod.Cipher import Cipher
from SecurityMod.gurobiModelBuilder import GurobiModelBuilder

def round_spec_from_json(d: dict) -> dict:
    return {
        'round_type': d['round_type'],
        'linear_matrix': np.array(d['linear_matrix'], dtype=int),
        'nonlinear_pattern': np.array(d['nonlinear_pattern'], dtype=int),
        'transition_matrix': np.array(d['transition_matrix'], dtype=int),
    }

def tile_round_specs(round_specs: List[dict], total_rounds: int) -> List[dict]:
    """
    Repeat round_specs (length N) to fill exactly total_rounds rounds:
    floor(total_rounds/N) full repeats, plus a (total_rounds mod N)
    length prefix. Handles total_rounds < N correctly too (just a prefix
    of the block, no full repeats).

    Reduces exactly to the base-1 case when N=1: tile_round_specs([X], T)
    == [X] * T for all T.
    """
    n = len(round_specs)
    if n == 0:
        return []
    full_repeats = total_rounds // n
    remainder = total_rounds % n
    return round_specs * full_repeats + round_specs[:remainder]


class Gen:
    """Holds (s, m, r); build_cipher_from_round_specs as in the round generator of the search code."""
    def __init__(self, s, m, r):
        self.s, self.m, self.r = s, m, r

    def build_cipher_from_round_specs(self, round_specs: List[dict]) -> Cipher:
        """
        Assemble a Cipher from a list of round_spec dicts (as produced by
        generate_round_spec). This is what a GA calls after crossover /
        mutation has produced a new sequence of round_specs -- it never
        regenerates structure, only reassembles it, so crossover actually
        recombines real structure rather than just labels.
        """
        cipher = Cipher(s=self.s, m=self.m, r=self.r)
        for spec in round_specs:
            cipher.add_linear_layer(matrix=spec['linear_matrix'])
            cipher.add_nonlinear_pattern(
                nonlinear_pattern=spec['nonlinear_pattern'],
                with_transition=True,
                transition_matrix=spec['transition_matrix']
            )
        return cipher


NO_COLLISION = 999.0


class StrictBuilder(GurobiModelBuilder):
    """GurobiModelBuilder with a full collision at the end: state AND memory zero.
    period: the design's period P (base_n); the first message difference is then restricted to rounds
    1..P. Lossless under the full-collision notion: a collision starting later, shifted back by a
    multiple of P, is a collision of the same design with the same active S-boxes that ends earlier and
    is padded with zero rounds (benchmark of 2026-10-26: same values on 44 candidates). None: any round
    of the window (message_symmetry='sum_all')."""

    def __init__(self, *args, period: Optional[int] = None, **kwargs):
        super().__init__(*args, **kwargs)
        self.period = period

    def _add_active_input_constraints(self):
        if self.period is None:
            return super()._add_active_input_constraints()
        for block in range(self.cipher.s):
            self._set_block_to_zero(self.x[0][block])
        self.model.addConstr(
            gp.quicksum(self.m[t][b][k] for t in range(min(self.period, self.num_transitions))
                        for b in range(self.cipher.m) for k in range(16)) >= 1,
            name='active_message_first_period')

    def _add_zero_output_constraint(self):
        super()._add_zero_output_constraint()
        for j in range(self.cipher.r):
            self._set_block_to_zero(self.r[self.num_transitions][j], constraint_name=f'_final_mem{j}_zero')


def strict_solve(gen, round_specs, num_rounds, threads, linear_incompatibility=False,
                 output_dir='gurobi_results/strict', file_prefix='strict', write_trail_files=False):
    """Strict minimum number of active S-boxes of round_specs tiled to num_rounds rounds.
    Returns (value, builder): value = int, NO_COLLISION (no collision in the window) or
    None (no message-active round at all). The caller disposes the builder."""
    cipher = gen.build_cipher_from_round_specs(tile_round_specs(round_specs, num_rounds))
    b = StrictBuilder(cipher, active_input='messages', zero_output=True, message_symmetry='sum_all',
                      linear_incompatibility=linear_incompatibility, period=len(round_specs))
    res = b.build_and_solve(output_dir=output_dir, file_prefix=file_prefix, num_threads=threads,
                            write_trail_files=write_trail_files)
    if res.get('degenerate_no_message', False):
        return None, b
    if res['status'] == GRB.OPTIMAL:
        return int(round(res['objective'])), b
    if res['status'] == GRB.INFEASIBLE:
        return NO_COLLISION, b
    raise RuntimeError(f"Gurobi status {res['status']} ({file_prefix})")


class TrailBuilder(GurobiModelBuilder):
    """Best differential trail (LeMac's Model(rho, lin, output=False)): zero state and memory at the
    start, a message difference in the FIRST round (some active byte of round 1's message), output free.
    column0: restrict that active byte to column 0 of round 1's message (bytes 0-3, column-major).
    Lossless: rotating all 16-byte words by one column commutes with ShiftRows, MixColumns (branch
    number and the linear-incompatibility constraints are column-wise) and the word-level XORs, so
    every trail has a column-rotated copy with an active byte in column 0 of its first message."""

    def __init__(self, *args, column0: bool = True, **kwargs):
        super().__init__(*args, **kwargs)
        self.column0 = column0

    def _add_active_input_constraints(self):
        for block in range(self.cipher.s):
            self._set_block_to_zero(self.x[0][block])
        bytes_ = range(4) if self.column0 else range(16)
        self.model.addConstr(gp.quicksum(self.m[0][b][k] for b in range(self.cipher.m) for k in bytes_) >= 1,
                             name='active_message_first_round')


def trail_solve(gen, round_specs, num_rounds, threads, linear_incompatibility=False, column0=True,
                output_dir='gurobi_results/trail', file_prefix='trail', write_trail_files=False,
                keep_best=False, time_limit=None, phases='all'):
    """Minimum number of active S-boxes over all num_rounds-round trails (output free) of the periodic
    design round_specs, whatever the phase at which the first message difference enters: one solve per
    message-active phase k (design rotated to start at phase k, message difference in its first round),
    minimum over the phases. Returns (value, phase, builder or None); value None = no message round at
    all. With keep_best, the builder of the minimising phase is returned (caller disposes it).
    time_limit (seconds per phase solve): a solve that hits it contributes the lower bound Gurobi has proven
    (rounded up), never more than the true minimum, so the returned value is still a valid lower bound on
    every trail; used for GA scoring only (prevents a few very slow solves from stalling a generation).
    phases='first': only the FIRST message-active round of the period is a start (one solve, the PetitMac-style
    "difference injected in the first round"); NOT a bound on trails starting at the other message rounds."""
    P = len(round_specs)
    best = (None, None, None)
    starts = [k for k in range(P) if round_specs[k]['round_type'] == 'with_msg']
    if phases == 'first':
        starts = starts[:1]
    for k in starts:
        rot = round_specs[k:] + round_specs[:k]
        b = TrailBuilder(gen.build_cipher_from_round_specs(tile_round_specs(rot, num_rounds)),
                         active_input='messages', zero_output=False, message_symmetry='sum_all',
                         linear_incompatibility=linear_incompatibility, column0=column0)
        res = b.build_and_solve(output_dir=output_dir, file_prefix=f"{file_prefix}_phase{k + 1}",
                                num_threads=threads, write_trail_files=write_trail_files, time_limit=time_limit)
        if res['status'] == GRB.OPTIMAL:
            v = int(round(res['objective']))
        elif res['status'] == GRB.TIME_LIMIT and time_limit:
            v = int(math.ceil(b.model.ObjBound - 1e-6))      # proven lower bound for this phase
        else:
            b.dispose()
            raise RuntimeError(f"Gurobi status {res['status']} ({file_prefix}, phase {k + 1})")
        if best[0] is None or v < best[0]:
            if best[2] is not None:
                best[2].dispose()
            best = (v, k + 1, b if keep_best else None)
            if not keep_best:
                b.dispose()
        else:
            b.dispose()
    return best


class AuthorsModel(GurobiModelBuilder):
    def _add_active_input_constraints(self):
        for b in range(self.cipher.s): self._set_block_to_zero(self.x[0][b])
        self.model.addConstr(gp.quicksum(self.m[0][b][0] for b in range(self.cipher.m)) >= 1)
    def _add_zero_output_constraint(self):
        for j in range(self.cipher.r): self._set_block_to_zero(self.r[self.num_transitions][j])
        for b in range(self.cipher.m): self._set_block_to_zero(self.m[self.num_transitions - 1][b])
