"""Mean speed over many runs on ONE physical core (variant of run_bench.py).

- The core: CORE (both thread ids, e.g. 13,37) if given, else the quietest physical core whose threads are all < 5%
  busy over 10 s. The whole batch stays on this core: every run is pinned (taskset) to its first thread.
- A round = every size, and for each size every implementation, once (bench_<size>: N MACs, c/B per MAC). The
  rounds are repeated until RUNS good rounds exist.
- A round is good when the other thread(s) of the core were < 5% busy during the round and every run printed its N
  values. Otherwise the round is discarded, the core is waited for (all threads < 5% over 10 s) and the round redone.
- Per implementation and size: mean = mean of all RUNS x 1000 values (= total cycles / total bytes), the RUNS run
  means, a 95% interval of the mean (t over the run means), and for reference the median of all values and the
  median of the run medians. Raw values: WORK/runs_mean/<v>_<size>_<round>.txt.
Env: WARMUP_ROUNDS=k (the first k complete rounds are run but not recorded; used for >= 1 MB, where the first
  runs after the core was idle are up to 2x slow), WARMUP=1 (one unmeasured run per implementation before each size).
Usage: python run_bench_mean.py WORK OUT_JSON RUNS SIZES CORE|auto VARIANT...
  SIZES: comma-separated size[:N] (bytes, MACs per run printed by bench_<size>, default 1000); VARIANT: a folder WORK/<v> with bench_<size> binaries.
"""
import json, math, os, statistics, subprocess, sys, time

W, OUT, RUNS, CORE, VARS = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[5], sys.argv[6:]
SIZES = [int(x.split(':')[0]) for x in sys.argv[4].split(',')]                    # size[:MACs per run, default 1000]
NEXP = {int(x.split(':')[0]): int(x.split(':')[1]) if ':' in x else 1000 for x in sys.argv[4].split(',')}
WARMUP = os.environ.get('WARMUP', '0') == '1'   # env WARMUP=1: one unmeasured run of each implementation before each size
WARMUP_ROUNDS = int(os.environ.get('WARMUP_ROUNDS', '0'))   # env WARMUP_ROUNDS=k: the first k good rounds are not recorded
T975 = {9: 2.262, 19: 2.093, 29: 2.045, 49: 2.010, 99: 1.984}


def snap():
    d = {}
    for l in open('/proc/stat'):
        if l.startswith('cpu') and l[3].isdigit():
            f = l.split(); v = list(map(int, f[1:])); d[int(f[0][3:])] = (sum(v[:8]), v[3] + v[4])
    return d


busy = lambda a, b, c: 1 - (b[c][1] - a[c][1]) / max(1, b[c][0] - a[c][0])
log = lambda *a: print(time.strftime('%F %T'), *a, flush=True)


def siblings(c):
    out = []
    for part in open(f'/sys/devices/system/cpu/cpu{c}/topology/thread_siblings_list').read().strip().split(','):
        lo, _, hi = part.partition('-'); out += range(int(lo), int(hi or lo) + 1)
    return tuple(sorted(out))


def quiet(core):
    a = snap(); time.sleep(10); b = snap()
    return max(busy(a, b, t) for t in core), {t: round(busy(a, b, t), 4) for t in core}


if CORE == 'auto':
    while True:
        a = snap(); time.sleep(10); b = snap()
        m, core = min((max(busy(a, b, t) for t in c), c) for c in sorted({siblings(c) for c in os.sched_getaffinity(0)}))
        if m < 0.05:
            break
else:
    core = tuple(int(x) for x in CORE.split(','))
    assert core == siblings(core[0]), f'{core} is not one physical core ({siblings(core[0])})'
cpu, others = core[0], core[1:]
os.sched_setaffinity(0, set(os.sched_getaffinity(0)) - set(core))   # this runner never runs on the measured core
log(f'core {core}: runs pinned to CPU {cpu}; {RUNS} rounds x sizes {SIZES} x {VARS}')
R = os.path.join(W, 'runs_mean'); os.makedirs(R, exist_ok=True)
vals = {v: {s: [] for s in SIZES} for v in VARS}
good, redone, twin, warm_done = 0, 0, [], 0
t0 = time.time()
need_wait = True                                   # wait for a quiet core at the start and after a discarded round
while good < RUNS:
    while need_wait:
        m, st = quiet(core)
        if m < 0.05:
            need_wait = False
        else:
            log(f'  core busy {st}, waiting')
    r0 = snap(); got = {v: {} for v in VARS}; ok = True
    for s in SIZES:
        if WARMUP:                                 # one unmeasured run of every implementation at this size first
            for v in VARS:
                subprocess.run(['taskset', '-c', str(cpu), os.path.join(W, v, f'bench_{s}')], capture_output=True)
        for v in VARS:
            p = subprocess.run(['taskset', '-c', str(cpu), os.path.join(W, v, f'bench_{s}')], capture_output=True, text=True)
            x = [float(t) for t in p.stdout.split()]
            ok &= len(x) == NEXP[s]
            got[v][s] = (x, p.stdout)
    r1 = snap(); during = max((busy(r0, r1, t) for t in others), default=0)
    if not ok or during >= 0.05:
        redone += 1; need_wait = True
        log(f'  round discarded (other thread {100 * during:.1f}% busy, complete {ok}); redo')
        continue
    if warm_done < WARMUP_ROUNDS:
        warm_done += 1
        log(f'  warm-up round {warm_done}/{WARMUP_ROUNDS} done (not recorded)')
        continue
    good += 1; twin.append(round(during, 4))
    for v in VARS:
        for s in SIZES:
            vals[v][s].append(got[v][s][0])
            open(os.path.join(R, f'{v}_{s}_{good}.txt'), 'w').write(got[v][s][1])
    if good % 10 == 0 or good == RUNS:
        log(f'  {good}/{RUNS} rounds, {redone} redone, {time.time() - t0:.0f} s')
res = {}
for v in VARS:
    res[v] = {}
    for s in SIZES:
        runs = vals[v][s]; allv = [y for x in runs for y in x]
        rm = [statistics.mean(x) for x in runs]; mean = statistics.mean(allv)
        t = T975.get(len(rm) - 1, 1.96)
        res[v][str(s)] = dict(mean=round(mean, 5), ci95=round(t * statistics.stdev(rm) / math.sqrt(len(rm)), 5) if len(rm) > 1 else None,
                              run_means=[round(y, 5) for y in rm], n_values=len(allv),
                              median_all=statistics.median(allv),
                              median_of_run_medians=statistics.median(statistics.median(x) for x in runs))
        log(f'  {v:22s} {s:9d} B: mean {mean:.4f} c/B ({len(allv)} MACs)')
json.dump(dict(core=list(core), pinned_cpu=cpu, rounds=RUNS, warmup_rounds=WARMUP_ROUNDS, warmup_runs_per_size=WARMUP, rounds_redone=redone, sizes=SIZES,
               other_threads_busy_per_round=twin, results=res, time_utc=time.strftime('%FT%TZ', time.gmtime()),
               seconds=round(time.time() - t0)), open(OUT, 'w'), indent=1)
log('DONE')
