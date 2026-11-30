import gurobipy as gp
from gurobipy import GRB
import numpy as np
from typing import Optional, List
from datetime import datetime
import os
import time
from CipherMod.Cipher import Cipher, NonlinearPattern
import config


class GurobiModelBuilder:
    """Builds and solves Gurobi model directly from a Cipher object.

    Adapted for candidates built with per-round message_active control
    (see RandomCandidateGenerator.round_types / SearchTools/transitionMatrixGen.py
    in this folder). Two behavioural changes vs. the original builder:

    1. _force_zero_no_message_rounds() hard-constrains every no_msg
       round's message variables to zero (their transition matrix already
       gives them zero coefficient, so they'd otherwise be unconstrained
       free variables). This closes an exploit where the solver could
       satisfy the activation constraint by activating a no-op byte in a
       no_msg round for free -- see message_symmetry in __init__ for the
       two forms the activation constraint itself can take.

    2. If NO transition has any message influence at all (round_types is
       entirely 'no_msg'), the cipher is provably 0 active S-boxes at any
       round count -- the message can never enter the state. This is
       short-circuited before touching Gurobi at all, since it's not a bug
       to fix, it's the correct answer for a degenerate construction, and
       solving for it wastes time in a search loop that will encounter many
       of these when combining 'bad' all-no_msg individuals with 'good' ones.
    """

    def __init__(self, cipher: Cipher, active_input: str = 'messages',
                 zero_output: bool = True, linear_incompatibility: bool = False,
                 message_symmetry: str = 'sum_all'):
        """
        Args:
            cipher: Cipher object to build model for
            active_input: Where active bytes come from ('state' or 'messages')
            zero_output: If True, constrain final output state to all zeros
            linear_incompatibility: If True, add constraints to prevent linear incompatibilities
            message_symmetry: How the active_input='messages' activation
                constraint is formed:
                  'sum_all' (default) -- sum message bytes across ALL
                    rounds, >= 1. Safe for ANY cipher structure (uniform
                    or heterogeneous, any round order), since no_msg
                    rounds are hard-zeroed by _force_zero_no_message_rounds
                    and structurally can't contribute. Use this whenever
                    rounds may differ in structure (e.g. base-N sequences).
                  'first_round_byte0' -- force byte 0 of round 0's message
                    to be active specifically (sum over message blocks'
                    byte-0 only, >= 1). This is the LeMac/PetitMac paper's
                    own symmetry-breaking constraint (Section 5.2): valid
                    ONLY when every round of the cipher is an identical
                    repeat of the same round structure (e.g. a base-1
                    candidate's fixed-round-count evaluation) -- any trail
                    can then be shifted forward so its first active byte
                    lands at round 0, column/row 0, with no loss of
                    generality. Do NOT use this for heterogeneous
                    sequences (different round structures at different
                    positions, or tiled multi-round blocks) -- the shift
                    argument doesn't hold there and this could exclude
                    legitimate trails.
                  'first_active_round_byte0' -- force byte 0 of the FIRST
                    round whose transition matrix actually has non-zero
                    message columns (dynamically detected via
                    _first_message_active_transition -- handles ciphers
                    where round 0 itself is 'no_msg' and the message only
                    genuinely enters later). Faster than 'sum_all' for
                    heterogeneous sequences, but -- UNLIKE 'first_round_byte0'
                    -- this is NOT a lossless symmetry for base-N: since
                    rounds can have different structures, the true minimum
                    trail might have its message active at a LATER
                    with_msg round instead of the first one, which this
                    constraint would exclude. Use only when a modest risk
                    of overstating security (missing a lower true minimum
                    in rare cases) is an acceptable tradeoff for search
                    speed -- e.g. exploratory GA/SA runs, not a final
                    security claim.
        """
        if active_input not in ['state', 'messages']:
            raise ValueError("active_input must be 'state' or 'messages'")

        if active_input == 'messages' and cipher.m == 0:
            raise ValueError("active_input='messages' requires m > 0")

        if message_symmetry not in ('sum_all', 'first_round_byte0', 'first_active_round_byte0'):
            raise ValueError("message_symmetry must be 'sum_all', 'first_round_byte0', or 'first_active_round_byte0'")

        self.cipher = cipher
        self.active_input = active_input
        self.zero_output = zero_output
        self.linear_incompatibility = linear_incompatibility
        self.message_symmetry = message_symmetry

        self.model = None
        self.env = None

        self.x = None
        self.y = None
        self.z = None
        self.m = None
        self.r = None
        self.t = None
        self.d = None

        self.x_hat = None
        self.t_hat = None

        self.num_rounds = 0
        self.num_transitions = 0

    # =========================================================================
    # DEGENERATE-CASE DETECTION
    # =========================================================================

    def _first_message_active_transition(self) -> Optional[int]:
        """
        Return the index (among transition matrices, i.e. nonlinear layers
        with a transition) of the first transition whose message columns
        (columns 0..m-1) are not entirely zero. Returns None if no such
        transition exists -- i.e. the message never influences the cipher
        at all, at any round.

        Used only for the optional short-circuit in build_and_solve() (a
        pure speed optimization -- skip Gurobi entirely when the answer is
        already known). Correctness no longer depends on this: see
        _force_zero_no_message_rounds and _add_active_input_constraints,
        which handle the general case (including this degenerate one)
        correctly via hard constraints, without needing to know which
        transition is "first".
        """
        trans_idx = 0
        for tm in self.cipher.transition_matrices:
            if tm is None:
                continue
            message_cols = tm[:, :self.cipher.m]
            if np.any(message_cols):
                return trans_idx
            trans_idx += 1
        return None

    def has_any_active_message_transition(self) -> bool:
        """True if at least one transition's message columns are non-zero."""
        return self._first_message_active_transition() is not None

    # =========================================================================
    # HELPER FUNCTIONS FOR CONSTRAINTS
    # =========================================================================

    def _add_binary_xor_constraints(self, a, b, c, constraint_name=""):
        """c = a XOR b"""
        self.model.addConstr(c >= a - b, name='xor_' + constraint_name + '_1\t')
        self.model.addConstr(c >= b - a, name='xor_' + constraint_name + '_2\t')
        self.model.addConstr(c <= a + b, name='xor_' + constraint_name + '_3\t')

    def _add_large_weight_xor_constraints(self, xor_vars: List, constraint_name: str = ""):
        """xor_vars[0] = XOR(xor_vars[1:]) -- ANY number of inputs >= 2 (>= 3 vars total), byte-level
        truncated differences (1 = active byte). Exactly 2 inputs keeps the 3-inequality binary encoding.
        3+ inputs use the truncated XOR rule of the LeMac/PetitMac authors' MILP (add_xor in
        LemacBenchmarkingCodes/General_MILP_model.py): among all the words of the XOR, never exactly one
        active byte, i.e. every variable is at most the sum of the others.
        (Fixed 2026-10-28: 3+ inputs used to be the parity rule sum == 2q, which is exact for bit values but
        wrong for byte activity -- it forbade three active bytes cancelling and two active inputs giving an
        active output -- so it over-constrained the model.)
        """
        if len(xor_vars) < 3:
            raise ValueError(f"xor_vars must have at least 3 entries (1 output + >= 2 inputs), got {len(xor_vars)}.")

        if len(xor_vars) == 3:
            a, b, c = xor_vars
            self._add_binary_xor_constraints(a, b, c, constraint_name=constraint_name)
            return

        for i, v in enumerate(xor_vars):
            self.model.addConstr(
                gp.quicksum(xor_vars[j] for j in range(len(xor_vars)) if j != i) - v >= 0,
                name=f'xor_{constraint_name}_{i}\t'
            )

    def _add_mds_constraints(self, input_vars: List, output_vars: List, indicator, constr_name=""):
        """MDS (MixColumns) constraints with branch number 5."""
        self.model.addConstr(
            gp.quicksum(input_vars) + gp.quicksum(output_vars)
            >= 5 * indicator,
            name='mc_condition_' + constr_name + '\t'
        )
        for var in input_vars + output_vars:
            self.model.addConstr(indicator >= var,
                                  name='mc_condition_' + constr_name + '\t')

    def _add_inverse_mds_constraints(self, original_vars: List, hatted_vars: List, indicator, constr_name=""):
        self._add_mds_constraints(original_vars, hatted_vars, indicator, constr_name=constr_name)

    def _copy_block_to_block(self, src_block, dst_block, constraint_name: Optional[str] = None):
        for byte in range(16):
            self.model.addConstr(dst_block[byte] == src_block[byte], name='copy_condition' + (constraint_name or ''))

    def _set_block_to_zero(self, block, constraint_name: Optional[str] = None):
        for byte in range(16):
            self.model.addConstr(block[byte] == 0, name='zero_condition' + (constraint_name or ''))

    # =========================================================================
    # BUILD AND SOLVE
    # =========================================================================

    def build_and_solve(self, output_dir='gurobi_results', file_prefix='model',
                         pool_search_mode=0, time_limit=None,
                         auto_compile_latex_trail=False, num_threads=1,
                         write_trail_files=None) -> dict:
        """
        Build the complete model and solve it.

        Returns dict with keys: 'status', 'objective', 'solve_time', 'model',
        and optionally 'files'. If the cipher has no message-active
        transition at all (round_types entirely 'no_msg'), returns a
        short-circuited result with objective=0, solve_time=0, and
        model=None, without calling Gurobi -- this is a pure speed
        optimization for a search loop that will encounter many such
        degenerate individuals; correctness no longer depends on it, since
        _force_zero_no_message_rounds() + _add_active_input_constraints()
        would correctly return INFEASIBLE for the same case if this
        short-circuit were removed (both should be treated as the worst
        possible fitness by callers).

        write_trail_files: whether to write trail.txt + generate the LaTeX
            (.tex, optionally compiled to .pdf via auto_compile_latex_trail)
            on an OPTIMAL solve. None (default) defers to
            config.GurobiWriteTrailFiles -- pass True/False explicitly to
            override the global config for this one call (e.g.
            verify_top_k.py always passes True for its final, trustworthy
            candidates regardless of what a search loop set the config to).
            Has no effect when config.GurobiTrailOutputLogPrinting is False,
            since that's what controls whether output files are set up at
            all.
        """
        if not self.has_any_active_message_transition() and self.active_input == 'messages':
            if config.GurobiExtraPrinting:
                print("=" * 80)
                print("SHORT-CIRCUIT: no transition has any message influence")
                print("(round_types is entirely 'no_msg' for this candidate)")
                print("The message can never enter the state -- the model would")
                print("be INFEASIBLE anyway once solved (active_message_input")
                print("can't be satisfied when every message var is forced to")
                print("zero). Skipping Gurobi as a speed optimization only.")
                print("=" * 80)
            return {
                'status': GRB.INFEASIBLE,
                'objective': None,
                'solve_time': 0.0,
                'model': None,
                'degenerate_no_message': True,
            }

        if config.GurobiExtraPrinting:
            print("=" * 80)
            print("BUILDING GUROBI MODEL")
            print("=" * 80)
            print(f"Cipher: s={self.cipher.s}, m={self.cipher.m}, r={self.cipher.r}")
            print(f"Layers: {self.cipher.num_layers}")
            print(f"Active input: {self.active_input}")
            print(f"Zero output: {self.zero_output}")
            print(f"Linear incompatibility: {self.linear_incompatibility}")
            print("=" * 80)

        if config.GurobiTrailOutputLogPrinting:
            files = self._setup_output_files(output_dir, file_prefix)

        if config.GurobiConsoleOutput == 1:
            self.model = gp.Model("cipher_model")
            self.model.setParam('OutputFlag', config.GurobiConsoleOutput)
        else:
            self.env = gp.Env(empty=True)
            self.env.setParam('OutputFlag', config.GurobiConsoleOutput)
            self.env.start()
            self.model = gp.Model(env=self.env)

        if config.GurobiTrailOutputLogPrinting:
            self.model.Params.LogFile = files['log']

        self.model.Params.PoolSearchMode = pool_search_mode
        self.model.Params.Threads = num_threads
        if time_limit:
            self.model.Params.TimeLimit = time_limit

        self._calculate_num_rounds()

        if config.GurobiExtraPrinting:
            print("\n🔨 Building model...")
        self._create_round_variables()
        self._force_zero_no_message_rounds()
        self._add_layers()
        self._add_active_input_constraints()
        self._add_zero_output_constraint()
        self._add_objective()

        if config.GurobiTrailOutputLogPrinting:
            self.model.write(files['lp'])
        if config.GurobiExtraPrinting:
            print(f"   LP file: {files['lp']}")

        if config.GurobiExtraPrinting:
            print("\n🚀 Starting optimization...")
        start_time = time.time()
        self.model.optimize()
        elapsed_time = time.time() - start_time

        if config.GurobiExtraPrinting:
            print(f"⏱️  Solve time: {elapsed_time:.2f} seconds")

        if config.GurobiTrailOutputLogPrinting:
            result = {
                'status': self.model.status,
                'objective': self.model.objVal if self.model.status == GRB.OPTIMAL else None,
                'solve_time': elapsed_time,
                'model': self.model,
                'files': files
            }
        else:
            result = {
                'status': self.model.status,
                'objective': self.model.objVal if self.model.status == GRB.OPTIMAL else None,
                'solve_time': elapsed_time,
                'model': self.model
            }

        if config.GurobiTrailOutputLogPrinting:
            self._write_results(result, files)

            if self.model.status == GRB.OPTIMAL:
                print(f"\n✅ OPTIMAL SOLUTION FOUND!")
                print(f"   Objective: {self.model.objVal}")
                print(f"   Active S-boxes: {int(self.model.objVal)}")

                should_write_trail = (config.GurobiWriteTrailFiles if write_trail_files is None
                                       else write_trail_files)
                if should_write_trail:
                    self._print_trail_to_file(files['trail'])
                    print(f"   Trail saved: {files['trail']}")

                    try:
                        latex_result = self._generate_latex(files['latex'], auto_compile=auto_compile_latex_trail)
                        if auto_compile_latex_trail and latex_result and latex_result.endswith('.pdf'):
                            print(f"   PDF saved: {latex_result}")
                            files['pdf'] = latex_result
                        else:
                            print(f"   LaTeX saved: {files['latex']}")
                    except Exception as e:
                        print(f"   ⚠️ LaTeX generation failed: {e}")
                        import traceback
                        traceback.print_exc()

            elif self.model.status == GRB.INFEASIBLE:
                print("\n❌ MODEL IS INFEASIBLE")

            elif self.model.status == GRB.TIME_LIMIT:
                print("\n⏱️ TIME LIMIT REACHED")
                if self.model.SolCount > 0:
                    print(f"   Best objective: {self.model.objVal}")

            print("=" * 80)
        return result

    def dispose(self):
        """Frees the underlying Gurobi Model/Env C-side memory.

        gp.Model/gp.Env are not reliably reclaimed by Python's refcounting
        alone (Model<->Var/Constr form reference cycles, so they only die
        on a cyclic-GC pass) -- callers that build many models in one
        long-running process (e.g. the GA search's per-individual
        build_and_solve calls) MUST call this once they're done reading
        from result['model'], or memory grows unboundedly across
        generations until the process is OOM-killed. Safe to call
        multiple times or when nothing was ever built.
        """
        if self.model is not None:
            self.model.dispose()
            self.model = None
        if self.env is not None:
            self.env.dispose()
            self.env = None

    def _setup_output_files(self, output_dir, file_prefix):
        log_dir = os.path.join(output_dir, 'log')
        trails_dir = os.path.join(output_dir, 'trails')
        results_dir = os.path.join(output_dir, 'results')
        models_dir = os.path.join(output_dir, 'models')

        os.makedirs(log_dir, exist_ok=True)
        os.makedirs(trails_dir, exist_ok=True)
        os.makedirs(results_dir, exist_ok=True)
        os.makedirs(models_dir, exist_ok=True)

        base_filename = file_prefix

        return {
            'log': os.path.join(log_dir, f'{base_filename}.log'),
            'results': os.path.join(results_dir, f'{base_filename}_results.txt'),
            'trail': os.path.join(trails_dir, f'{base_filename}_trail.txt'),
            'latex': os.path.join(trails_dir, f'{base_filename}_trail.tex'),
            'lp': os.path.join(models_dir, f'{base_filename}.lp')
        }

    def _calculate_num_rounds(self):
        self.num_transitions = sum(1 for tm in self.cipher.transition_matrices if tm is not None)
        self.num_rounds = self.num_transitions if self.num_transitions > 0 else 1

    # =========================================================================
    # VARIABLE CREATION
    # =========================================================================

    def _create_round_variables(self):
        self.x = [[[self.model.addVar(vtype=GRB.BINARY, name=f"x_{i}_{j}_{k}")
                    for k in range(16)]
                   for j in range(self.cipher.s)]
                  for i in range(self.num_rounds + 1)]

        self.y = [[[self.model.addVar(vtype=GRB.BINARY, name=f"y_{i}_{j}_{k}")
                    for k in range(16)]
                   for j in range(self.cipher.s)]
                  for i in range(self.num_rounds)]

        self.z = [[[self.model.addVar(vtype=GRB.BINARY, name=f"z_{i}_{j}_{k}")
                    for k in range(16)]
                   for j in range(self.cipher.s)]
                  for i in range(self.num_rounds)]

        if self.cipher.m > 0 and self.num_transitions > 0:
            self.m = [[[self.model.addVar(vtype=GRB.BINARY, name=f"m_{i}_{j}_{k}")
                        for k in range(16)]
                       for j in range(self.cipher.m)]
                      for i in range(self.num_transitions)]

        if self.cipher.r > 0 and self.num_transitions > 0:
            self.r = [[[self.model.addVar(vtype=GRB.BINARY, name=f"r_{i}_{j}_{k}")
                        for k in range(16)]
                       for j in range(self.cipher.r)]
                      for i in range(self.num_transitions + 1)]

            for j in range(self.cipher.r):
                self._set_block_to_zero(self.r[0][j], constraint_name=f"_init_r0_block{j}")

        if self.num_transitions > 0:
            self.t = [[[self.model.addVar(vtype=GRB.BINARY, name=f"t_{i}_{j}_{k}")
                        for k in range(16)]
                       for j in range(self.cipher.s + self.cipher.r)]
                      for i in range(self.num_transitions)]

        self.d = [[[self.model.addVar(vtype=GRB.BINARY, name=f"d_{i}_{j}_{col}")
                    for col in range(4)]
                   for j in range(self.cipher.s)]
                  for i in range(self.num_rounds)]

        if self.linear_incompatibility and self.num_transitions > 0:
            self.x_hat = [[[self.model.addVar(vtype=GRB.BINARY, name=f"x_hat_{i}_{j}_{k}")
                            for k in range(16)]
                           for j in range(self.cipher.s)]
                          for i in range(self.num_rounds + 1)]

            self.t_hat = [[[self.model.addVar(vtype=GRB.BINARY, name=f"t_hat_{i}_{j}_{k}")
                            for k in range(16)]
                           for j in range(self.cipher.s + self.cipher.r)]
                          for i in range(self.num_transitions)]

            if self.cipher.m > 0:
                self.m_hat = [[[self.model.addVar(vtype=GRB.BINARY, name=f"m_hat_{i}_{j}_{k}")
                                for k in range(16)]
                               for j in range(self.cipher.m)]
                              for i in range(self.num_transitions)]

            if self.cipher.r > 0:
                self.r_hat = [[[self.model.addVar(vtype=GRB.BINARY, name=f"r_hat_{i}_{j}_{k}")
                                for k in range(16)]
                               for j in range(self.cipher.r)]
                              for i in range(self.num_transitions + 1)]

    # =========================================================================
    # LAYER CONSTRAINTS
    # =========================================================================

    def _force_zero_no_message_rounds(self):
        """
        Hard-constrain msg[trans_idx] = 0 for every transition whose
        message columns are entirely zero in the transition matrix (i.e.
        every 'no_msg' round). This is what makes the simple, original
        active_message_input constraint (sum across ALL rounds >= 1) safe
        again: those variables are otherwise unconstrained (they don't
        appear in any other equation, since the transition matrix already
        has zero coefficient on them), so without this, Gurobi could
        satisfy 'at least one active message byte' by activating a
        no-op byte in a no_msg round for free, at zero S-box cost --
        exactly the same exploit as the original active_message_input
        bug (summing across all rounds let the solver activate the last
        round's message, which never fed an S-box), just relocated to a
        different round.

        With this constraint in place, only genuinely message-active
        rounds can satisfy the activation constraint, regardless of which
        one Gurobi picks -- no need to track "the first" active transition.
        """
        if self.cipher.m == 0 or self.num_transitions == 0:
            return

        trans_idx = 0
        for tm in self.cipher.transition_matrices:
            if tm is None:
                continue
            message_cols = tm[:, :self.cipher.m]
            if not np.any(message_cols):
                for block in range(self.cipher.m):
                    self._set_block_to_zero(
                        self.m[trans_idx][block],
                        constraint_name=f"_no_msg_round_{trans_idx}_block{block}_zero"
                    )
            trans_idx += 1

    def _add_layers(self):
        round_idx = 0
        layer_idx = 0
        transition_idx = 0

        while layer_idx < len(self.cipher.layers):
            layer_type, layer_data = self.cipher.layers[layer_idx]

            if layer_type == 'linear':
                self._add_linear_layer(round_idx, layer_data)
                layer_idx += 1

            elif layer_type == 'nonlinear':
                self._add_nonlinear_layer(round_idx, layer_data)
                layer_idx += 1

                nonlinear_count = sum(1 for i in range(layer_idx)
                                       if self.cipher.layers[i][0] == 'nonlinear')
                transition_matrix = self.cipher.get_transition_matrix(nonlinear_count - 1)

                if transition_matrix is not None:
                    self._add_transition_layer(round_idx, transition_idx, transition_matrix)

                    if self.linear_incompatibility:
                        self._add_linear_incompatibility_constraints(
                            round_idx, transition_idx, pattern=layer_data,
                            constr_name=f"Lin_In_R{round_idx}_T{transition_idx}"
                        )

                    transition_idx += 1
                    round_idx += 1

    def _add_linear_layer(self, round_idx: int, matrix: np.ndarray):
        for out_block in range(self.cipher.s):
            input_blocks = [i for i, val in enumerate(matrix[out_block]) if val == 1]

            if len(input_blocks) == 0:
                self._set_block_to_zero(self.y[round_idx][out_block], constraint_name=f"L_R{round_idx}_B{out_block}_zero")

            elif len(input_blocks) == 1:
                in_block = input_blocks[0]
                self._copy_block_to_block(
                    self.x[round_idx][in_block],
                    self.y[round_idx][out_block],
                    constraint_name=f"L_R{round_idx}_B{out_block}_copy_from_{in_block}"
                )

            else:
                for byte in range(16):
                    xor_vars = [self.y[round_idx][out_block][byte]]
                    for in_block in input_blocks:
                        xor_vars.append(self.x[round_idx][in_block][byte])

                    self._add_large_weight_xor_constraints(xor_vars, constraint_name=f"L_R{round_idx}_B{out_block}_XOR_byte{byte}")

    def _add_nonlinear_layer(self, round_idx: int, pattern):
        if pattern.inactive_blocks:
            for block in pattern.inactive_blocks:
                self._copy_block_to_block(
                    self.y[round_idx][block],
                    self.z[round_idx][block]
                )

        if pattern.active_blocks:
            shiftrows_pattern = [
                [0, 5, 10, 15],
                [4, 9, 14, 3],
                [8, 13, 2, 7],
                [12, 1, 6, 11]
            ]

            for block in pattern.active_blocks:
                for col in range(4):
                    input_bytes = shiftrows_pattern[col]
                    output_bytes = [4 * col, 4 * col + 1, 4 * col + 2, 4 * col + 3]

                    input_vars = [self.y[round_idx][block][b] for b in input_bytes]
                    output_vars = [self.z[round_idx][block][b] for b in output_bytes]
                    indicator = self.d[round_idx][block][col]

                    self._add_mds_constraints(input_vars, output_vars, indicator)

    def _add_transition_layer(self, round_idx: int, trans_idx: int,
                               transition_matrix: np.ndarray):
        for out_idx in range(self.cipher.s + self.cipher.r):
            input_indices = [i for i, val in enumerate(transition_matrix[out_idx]) if val == 1]

            if len(input_indices) == 0:
                self._set_block_to_zero(self.t[trans_idx][out_idx], constraint_name=f"_trans_{trans_idx}_out{out_idx}_zero")

            elif len(input_indices) == 1:
                in_idx = input_indices[0]
                if in_idx < self.cipher.m:
                    self._copy_block_to_block(
                        self.m[trans_idx][in_idx],
                        self.t[trans_idx][out_idx]
                    )
                else:
                    self._copy_block_to_block(
                        self.r[trans_idx][in_idx - self.cipher.m],
                        self.t[trans_idx][out_idx]
                    )

            else:
                for byte in range(16):
                    xor_vars = [self.t[trans_idx][out_idx][byte]]
                    for in_idx in input_indices:
                        if in_idx < self.cipher.m:
                            xor_vars.append(self.m[trans_idx][in_idx][byte])
                        else:
                            xor_vars.append(self.r[trans_idx][in_idx - self.cipher.m][byte])

                    self._add_large_weight_xor_constraints(xor_vars, constraint_name=f"_trans_{trans_idx}_out{out_idx}_byte{byte}_")

        for block in range(self.cipher.s):
            for byte in range(16):
                self._add_binary_xor_constraints(
                    self.z[round_idx][block][byte],
                    self.t[trans_idx][block][byte],
                    self.x[round_idx + 1][block][byte]
                )

        if self.cipher.r > 0:
            for block in range(self.cipher.r):
                self._copy_block_to_block(
                    self.t[trans_idx][self.cipher.s + block],
                    self.r[trans_idx + 1][block]
                )

        if getattr(config, 'ImpliedRelations', False):
            self._add_implied_relations(trans_idx, transition_matrix, hatted=False)

    def _add_implied_relations(self, trans_idx: int, transition_matrix: np.ndarray, hatted: bool = False):
        """Implied linear relations among one step's words (option config.ImpliedRelations, off by default; 2026-10-29).
        Every output word of the transition (V and the new memory words) is a known XOR of the step's inputs (message
        and old memory words). For every set B of 2 or more outputs, XOR(B) equals the XOR of the inputs in the sum of
        their rows, a relation that holds for every real difference. The byte-level model checks each row on its own,
        so a relation shared by two rows is lost when a round is written with overlapping rows (e.g. PetitMac's
        R0' = M + R3 and R1' = M + R3 + R4 hide R1' = R0' + R4); adding it, with the same byte rule as any XOR (never
        exactly one active byte), removes trails that are impossible for real differences and keeps every real one, so
        the value stays a lower bound. Relations of more than config.ImpliedRelationsMaxWords words (default 5) are
        skipped. hatted=True adds the same relations on the LIN^-1 words (linear incompatibility)."""
        max_words = getattr(config, 'ImpliedRelationsMaxWords', 5)
        T = np.array(transition_matrix, dtype=int) % 2
        n_out, n_in = T.shape
        m, r = self.cipher.m, self.cipher.r
        if hatted:
            ins = [self.m_hat[trans_idx][i] for i in range(m)] + [self.r_hat[trans_idx][j] for j in range(r)]
            outs = [self.t_hat[trans_idx][k] for k in range(n_out)]
        else:
            ins = [self.m[trans_idx][i] for i in range(m)] + [self.r[trans_idx][j] for j in range(r)]
            outs = [self.t[trans_idx][k] for k in range(n_out)]
        tag = 'h' if hatted else 'p'
        for mask in range(1, 2 ** n_out):
            B = [k for k in range(n_out) if mask >> k & 1]
            if len(B) < 2:
                continue
            a = np.bitwise_xor.reduce(T[B], axis=0)
            words = [outs[k] for k in B] + [ins[i] for i in range(n_in) if a[i]]
            if len(words) > max_words:
                continue
            for byte in range(16):
                v = [w[byte] for w in words]
                if len(v) == 2:
                    self.model.addConstr(v[0] == v[1], name=f'_impl{tag}_{trans_idx}_{mask}_byte{byte}\t')
                else:
                    self._add_large_weight_xor_constraints(v, constraint_name=f'_impl{tag}_{trans_idx}_{mask}_byte{byte}')

    # =========================================================================
    # INPUT/OUTPUT CONSTRAINTS
    # =========================================================================

    def _add_active_input_constraints(self):
        """Add constraints based on active_input mode.

        For active_input='messages', the exact form depends on
        self.message_symmetry (see __init__ docstring): 'sum_all' sums
        message bytes across ALL rounds (safe for any cipher structure,
        since _force_zero_no_message_rounds() has already hard-zeroed
        every no_msg round's message variables -- they structurally can't
        contribute); 'first_round_byte0' forces byte 0 of round 0's
        message specifically, valid only for a uniformly-repeated round
        structure (the paper's own symmetry-breaking convention);
        'first_active_round_byte0' forces byte 0 of whichever round is
        dynamically detected as the first with non-zero message columns
        -- faster for heterogeneous sequences but NOT guaranteed lossless
        (see __init__ docstring for the tradeoff).

        If every round is 'no_msg' (round_types entirely degenerate), every
        message variable is zero everywhere, so any form of the
        constraint becomes infeasible -- Gurobi correctly reports
        INFEASIBLE rather than a false 0-active-S-box optimum. Callers
        should treat INFEASIBLE the same as objective=0 (worst case) when
        scoring candidates, since both indicate the message can never
        meaningfully enter the state.
        """
        if self.active_input == 'state':
            self.model.addConstr(
                gp.quicksum(self.x[0][block][byte]
                            for block in range(self.cipher.s)
                            for byte in range(16))
                >= 1,
                name='active_state_input'
            )

        elif self.active_input == 'messages':
            for block in range(self.cipher.s):
                self._set_block_to_zero(self.x[0][block])

            if self.cipher.m > 0 and self.num_transitions > 0:
                if self.message_symmetry == 'first_round_byte0':
                    self.model.addConstr(
                        gp.quicksum(self.m[0][block][0]
                                    for block in range(self.cipher.m))
                        >= 1,
                        name='message_symmetry_first_round_byte0'
                    )
                elif self.message_symmetry == 'first_active_round_byte0':
                    first_active = self._first_message_active_transition()
                    # build_and_solve() already short-circuits the fully
                    # degenerate (all no_msg) case before this method is
                    # ever reached, but guard defensively anyway.
                    if first_active is not None:
                        self.model.addConstr(
                            gp.quicksum(self.m[first_active][block][0]
                                        for block in range(self.cipher.m))
                            >= 1,
                            name='message_symmetry_first_active_round_byte0'
                        )
                else:
                    self.model.addConstr(
                        gp.quicksum(self.m[trans_idx][block][byte]
                                    for trans_idx in range(self.num_transitions)
                                    for block in range(self.cipher.m)
                                    for byte in range(16))
                        >= 1,
                        name='active_message_input'
                    )

    def _add_zero_output_constraint(self):
        if not self.zero_output:
            return

        for block in range(self.cipher.s):
            self._set_block_to_zero(self.x[self.num_rounds][block], constraint_name=f'_final_block{block}_zero')

    def _add_objective(self):
        obj_expr = 0

        for round_idx in range(self.num_rounds):
            layer_count = 0
            for layer_idx, (layer_type, layer_data) in enumerate(self.cipher.layers):
                if layer_type == 'nonlinear':
                    if layer_count == round_idx:
                        if layer_data.active_blocks:
                            for block in layer_data.active_blocks:
                                for byte in range(16):
                                    obj_expr += self.y[round_idx][block][byte]
                        break
                    layer_count += 1

        self.model.setObjective(obj_expr, GRB.MINIMIZE)

    # =========================================================================
    # LINEAR INCOMPATIBILITY CONSTRAINTS
    # =========================================================================

    def _add_linear_incompatibility_constraints(self, round_idx: int, trans_idx: int, pattern, constr_name="lin_incomp"):
        # NOTE: m_hat is tied to m unconditionally, every round (with_msg
        # or no_msg) -- per the LeMac/PetitMac paper's Eq.7, m_hat is
        # DEFINED as LIN^-1(m): a deterministic linear function of the
        # real message value, not an independent quantity with its own
        # freedom. For a no_msg round, _force_zero_no_message_rounds()
        # correctly forces the real m to 0 (a valid WLOG, since the
        # message can't affect R^{t+1} or V^t at all that round -- any
        # nonzero choice there would be functionally identical to zero
        # everywhere else in the system). Since m=0 there, LIN^-1(0)=0
        # necessarily too -- m_hat has no legitimate freedom to be
        # anything else. An earlier version of this code skipped this
        # tie for no_msg rounds on the theory that m_hat "doesn't
        # correspond to a real quantity" there -- that reasoning was
        # wrong: m_hat is real (it's just m in a different, fixed linear
        # basis), so removing this constraint introduces spurious,
        # mathematically illegitimate freedom rather than fixing
        # anything. Reverted.
        if self.cipher.m > 0:
            self._add_inverse_linear_constraints(
                self.m[trans_idx],
                self.m_hat[trans_idx],
                self.cipher.m,
                f'm_{trans_idx}', constr_name
            )

        if self.cipher.r > 0:
            self._add_inverse_linear_constraints(
                self.r[trans_idx],
                self.r_hat[trans_idx],
                self.cipher.r,
                f'r_{trans_idx}', constr_name
            )

        self._add_inverse_linear_constraints(
            self.t[trans_idx],
            self.t_hat[trans_idx],
            self.cipher.s + self.cipher.r,
            f't_{trans_idx}', constr_name
        )

        self._add_inverse_linear_constraints(
            self.x[round_idx + 1],
            self.x_hat[round_idx + 1],
            self.cipher.s,
            f'x_{round_idx + 1}', constr_name
        )

        # trans_idx is already the correct sequential transition-matrix
        # index (maintained by _add_layers() in lockstep with round_idx,
        # the same way _add_transition_layer() uses it) -- recomputing it
        # here from self.cipher.layers[:round_idx + 1] undercounts (that
        # slice only advances one layer-list position per round, when
        # each round is actually a linear+nonlinear PAIR i.e. two layer
        # positions), landing on the WRONG transition matrix for every
        # round_idx > 0. That mismatch is a bug in itself: it fed t_hat's
        # Eq.7/Eq.8 derivation from an unrelated round's transition
        # matrix while every other variable in this function (t, m, r,
        # x, x_hat) is correctly indexed by trans_idx/round_idx, which
        # can manufacture a spurious linear-incompatibility conflict
        # between correctly-derived real values and a t_hat built from
        # the wrong routing -- i.e. reporting an otherwise-feasible trail
        # as INFEASIBLE for no real cryptographic reason.
        transition_matrix = self.cipher.get_transition_matrix(trans_idx)

        # As in the authors' model (tweakey_schedule in LemacBenchmarkingCodes/General_MILP_model.py): the schedule
        # XORs are applied to the LIN^-1 words in EVERY round, with or without a message, and the hatted memory output
        # of this step IS the hatted memory input of the next step (one variable there, an equality here).
        # Fixed 2026-10-28: no_msg rounds used to skip the hatted XORs, and r_hat[t+1] was tied to t_hat[t] only
        # through the MDS ties of both to the real word, so the model was weaker than the authors'.
        self._add_transition_hatted(trans_idx, transition_matrix)
        if getattr(config, 'ImpliedRelations', False):
            self._add_implied_relations(trans_idx, transition_matrix, hatted=True)
        for j in range(self.cipher.r):
            for byte in range(16):
                self.model.addConstr(
                    self.r_hat[trans_idx + 1][j][byte] == self.t_hat[trans_idx][self.cipher.s + j][byte],
                    name=f'_r_hat_{trans_idx + 1}_{j}_byte{byte}_from_t_hat\t')

        if pattern.active_blocks:
            for block in pattern.active_blocks:
                for byte in range(16):
                    self._add_binary_xor_constraints(
                        self.y[round_idx][block][byte],
                        self.t_hat[trans_idx][block][byte],
                        self.x_hat[round_idx + 1][block][byte], "Incomp\t"
                    )

    def _add_inverse_linear_constraints(self, original_blocks, hatted_blocks, num_blocks, var_name: str, constr_name=""):
        inv_shiftrows_pattern = [
            [0, 5, 10, 15],
            [4, 9, 14, 3],
            [8, 13, 2, 7],
            [12, 1, 6, 11]
        ]

        for block in range(num_blocks):
            for col in range(4):
                original_bytes = [col * 4, col * 4 + 1, col * 4 + 2, col * 4 + 3]
                inv_sr_bytes = inv_shiftrows_pattern[col]

                indicator = self.model.addVar(
                    vtype=GRB.BINARY,
                    name=f"ind_{var_name}_b{block}_c{col}"
                )

                original_vars = [original_blocks[block][b] for b in original_bytes]
                hatted_vars = [hatted_blocks[block][b] for b in inv_sr_bytes]

                self._add_inverse_mds_constraints(original_vars, hatted_vars, indicator, constr_name)

    def _add_transition_hatted(self, trans_idx: int, transition_matrix: np.ndarray):
        for out_idx in range(self.cipher.s + self.cipher.r):
            input_indices = [i for i, val in enumerate(transition_matrix[out_idx]) if val == 1]

            if len(input_indices) == 0:
                for byte in range(16):
                    self.model.addConstr(
                        self.t_hat[trans_idx][out_idx][byte] == 0,
                        name=f'_t_hat_{trans_idx}_out{out_idx}_byte{byte}_zero\t'
                    )

            elif len(input_indices) == 1:
                in_idx = input_indices[0]
                for byte in range(16):
                    if in_idx < self.cipher.m:
                        self.model.addConstr(
                            self.t_hat[trans_idx][out_idx][byte] ==
                            self.m_hat[trans_idx][in_idx][byte],
                            name=f'_t_hat_{trans_idx}_out{out_idx}_byte{byte}_copy_from_m{in_idx}\t'
                        )
                    else:
                        self.model.addConstr(
                            self.t_hat[trans_idx][out_idx][byte] ==
                            self.r_hat[trans_idx][in_idx - self.cipher.m][byte],
                            name=f'_t_hat_{trans_idx}_out{out_idx}_byte{byte}_copy_from_r{in_idx - self.cipher.m}\t'
                        )

            else:
                for byte in range(16):
                    xor_vars = [self.t_hat[trans_idx][out_idx][byte]]
                    for in_idx in input_indices:
                        if in_idx < self.cipher.m:
                            xor_vars.append(self.m_hat[trans_idx][in_idx][byte])
                        else:
                            xor_vars.append(self.r_hat[trans_idx][in_idx - self.cipher.m][byte])

                    self._add_large_weight_xor_constraints(
                        xor_vars, constraint_name=f'_t_hat_{trans_idx}_out{out_idx}_byte{byte}'
                    )

    # =========================================================================
    # OUTPUT FUNCTIONS
    # =========================================================================

    def _write_results(self, result, files):
        with open(files['results'], 'w') as f:
            f.write('=' * 80 + '\n')
            f.write('GUROBI OPTIMIZATION RESULTS\n')
            f.write('=' * 80 + '\n')
            f.write(f'Cipher Configuration:\n')
            f.write(f'  State blocks (s): {self.cipher.s}\n')
            f.write(f'  Message blocks (m): {self.cipher.m}\n')
            f.write(f'  Internal blocks (r): {self.cipher.r}\n')
            f.write(f'  Layers: {self.cipher.num_layers}\n')
            f.write(f'  Active input: {self.active_input}\n')
            f.write(f'  Zero output: {self.zero_output}\n')
            f.write(f'  Linear incompatibility: {self.linear_incompatibility}\n')
            f.write('=' * 80 + '\n\n')

            f.write(f'Start time: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}\n')
            f.write(f'Solve time: {result["solve_time"]:.2f} seconds\n')
            f.write('=' * 80 + '\n\n')

            if result['status'] == GRB.OPTIMAL:
                f.write('OPTIMAL SOLUTION FOUND!\n')
                f.write(f'Objective value: {result["objective"]}\n')
                f.write(f'Total active S-box inputs: {int(result["objective"])}\n')
            elif result['status'] == GRB.INFEASIBLE:
                f.write('MODEL IS INFEASIBLE\n')
            elif result['status'] == GRB.TIME_LIMIT:
                f.write('TIME LIMIT REACHED\n')
                if self.model.SolCount > 0:
                    f.write(f'Best objective: {self.model.objVal}\n')
            else:
                f.write(f'Optimization status: {result["status"]}\n')

            f.write('=' * 80 + '\n')

    def _print_trail_to_file(self, filename):
        def print_block(block_data):
            rows = []
            for row in range(4):
                row_str = ''
                for col in range(4):
                    byte_idx = col * 4 + row
                    row_str += "⬜ " if block_data[byte_idx] > 0.5 else "⬛ "
                rows.append(row_str)
            return rows

        with open(filename, 'w') as f:
            f.write('\n')
            f.write('=' * 80 + '\n')
            f.write('CIPHER STATE VISUALIZATION\n')
            f.write('=' * 80 + '\n')
            f.write('Legend: ⬛ = Inactive (0), ⬜ = Active (1)\n')
            f.write('=' * 80 + '\n\n')

            for round_idx in range(self.num_rounds + 1):
                f.write(f'Round {round_idx} Input (x[{round_idx}])\n')
                f.write('-' * 80 + '\n')

                all_blocks_rows = []
                for block in range(self.cipher.s):
                    block_data = [self.x[round_idx][block][byte].X for byte in range(16)]
                    all_blocks_rows.append(print_block(block_data))

                for row in range(4):
                    row_strs = [all_blocks_rows[block][row] for block in range(self.cipher.s)]
                    f.write("  ".join(row_strs) + "\n")

                block_labels = "  ".join([f"Bl-{i:2d}     " for i in range(self.cipher.s)])
                f.write(f"  {block_labels}\n\n")

                if round_idx < self.num_rounds:
                    f.write(f'After Linear (y[{round_idx}])\n')
                    f.write('-' * 80 + '\n')

                    all_blocks_rows = []
                    for block in range(self.cipher.s):
                        block_data = [self.y[round_idx][block][byte].X for byte in range(16)]
                        all_blocks_rows.append(print_block(block_data))

                    for row in range(4):
                        row_strs = [all_blocks_rows[block][row] for block in range(self.cipher.s)]
                        f.write("  ".join(row_strs) + "\n")

                    f.write(f"  {block_labels}\n\n")

                    f.write(f'After Nonlinear (z[{round_idx}])\n')
                    f.write('-' * 80 + '\n')

                    all_blocks_rows = []
                    for block in range(self.cipher.s):
                        block_data = [self.z[round_idx][block][byte].X for byte in range(16)]
                        all_blocks_rows.append(print_block(block_data))

                    for row in range(4):
                        row_strs = [all_blocks_rows[block][row] for block in range(self.cipher.s)]
                        f.write("  ".join(row_strs) + "\n")

                    f.write(f"  {block_labels}\n\n")

                    if round_idx < self.num_transitions and self.m is not None:
                        f.write(f'>>> MESSAGE INJECTION (Transition {round_idx}) <<<\n\n')

                        if self.cipher.m > 0:
                            f.write(f'Message Blocks (m[{round_idx}]):\n')
                            f.write('-' * 80 + '\n')
                            all_msg_rows = []
                            for block in range(self.cipher.m):
                                block_data = [self.m[round_idx][block][byte].X for byte in range(16)]
                                all_msg_rows.append(print_block(block_data))

                            for row in range(4):
                                row_strs = [all_msg_rows[block][row] for block in range(self.cipher.m)]
                                f.write("  " + "  ".join(row_strs) + "\n")

                            msg_labels = "  ".join([f"Msg{i:2d}     " for i in range(self.cipher.m)])
                            f.write(f"  {msg_labels}\n\n")

                        f.write('=' * 80 + '\n\n')

            f.write('=' * 80 + '\n')
            f.write('END OF TRAIL\n')
            f.write('=' * 80 + '\n')

    def _generate_latex(self, filename, auto_compile: bool = False):
        try:
            from SecurityMod.LatexTrailVisualizer import LatexTrailVisualizer

            vars_dict = {
                'x': {i: {j: {k: self.x[i][j][k] for k in range(16)}
                          for j in range(self.cipher.s)}
                      for i in range(self.num_rounds + 1)},
                'y': {i: {j: {k: self.y[i][j][k] for k in range(16)}
                          for j in range(self.cipher.s)}
                      for i in range(self.num_rounds)},
                'z': {i: {j: {k: self.z[i][j][k] for k in range(16)}
                          for j in range(self.cipher.s)}
                      for i in range(self.num_rounds)},
            }

            if self.m is not None:
                vars_dict['msg'] = {i: {j: {k: self.m[i][j][k] for k in range(16)}
                                         for j in range(self.cipher.m)}
                                     for i in range(self.num_transitions)}

            if self.r is not None:
                vars_dict['internal'] = {i: {j: {k: self.r[i][j][k] for k in range(16)}
                                              for j in range(self.cipher.r)}
                                          for i in range(self.num_transitions + 1)}

            if self.t is not None:
                for i in range(self.num_transitions):
                    vars_dict[f'trans{i}'] = {j: {k: self.t[i][j][k] for k in range(16)}
                                               for j in range(self.cipher.s + self.cipher.r)}

            visualizer = LatexTrailVisualizer(self.cipher, self.model, vars_dict)
            result = visualizer.generate(filename, auto_compile=auto_compile)

            if result and result.get('compiled', False):
                return result['pdf']
            else:
                return filename

        except ImportError:
            raise ImportError("LatexTrailVisualizer not found")
        except Exception as e:
            print(f"   ⚠️ Error during LaTeX generation: {e}")
            import traceback
            traceback.print_exc()
            return filename