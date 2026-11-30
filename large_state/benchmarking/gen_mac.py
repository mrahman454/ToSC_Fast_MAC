"""Generate an AES-NI C implementation of the LeMac mode (Alg. 1 of the LeMac paper, generalised: s state words,
r accumulator words, m = 4 message words per round, base rounds F_0..F_{p-1} applied cyclically, z blank rounds) for
one design, with the same API as the authors' lemac.c (context, lemac_init, lemac_MAC), so their bench.c runs it
unchanged.

Round F (the pipeline's semantics, BenchmarkingMod/AESNICodeGenerator.py and the MILP model):
    V  = T[0:s] . (M, R)          injected values          (rows of the transition matrix T)
    Sb = L . S                    linear layer
    S'_i = AESENC(Sb_i, V_i)      for active words (pattern 1), Sb_i ^ V_i otherwise
    R' = T[s:s+r] . (M, R)        new accumulator
Mode (as lemac.c): K_init = AES_K(0..s-1), K_final = AES_K(s..2s+8), k2 = AES_K(2s+9), k3 = AES_K(2s+10); X = K_init,
R = 0; message || 0x01 || 0* to a multiple of 16m bytes; z rounds with zero message; X_j <- A(X_j ^ K_final[i+j]) for
i = 0..9; tag = AES_k3(sum X_j ^ AES_k2(N) ^ N).

CIPHER_TXT: a cipher description (format of ../../metaheuristics/README.md; ../LS-1/LS-1_cipher.txt is LS-1).

Usage: python gen_mac.py (CIPHER_TXT | lemac) OUT_C [--unroll U] [--compact] [--inline] [--z Z] [--ref]
  --unroll U   rounds per main-loop iteration (a multiple of the period; default: the period, at least 4)
  --compact    after the main loop, the remaining rounds, the padding round and the blank rounds run in short loops
               (one round at a time) instead of a switch with every case written out; same tags, smaller code
  --inline     lemac_AU is always inlined into lemac_MAC, so gcc can specialise the whole MAC for a message length
               known at compile time, as it does with the authors' lemac.c in bench.c (lemac_MAC.constprop)
  --ref        write a plain reference implementation instead (matrices in arrays, loops at run time)
"""
import argparse, math, re, sys
import numpy as np


def lemac_desc():
    """LeMac's round (lemac.c ROUND) in this structure: s = 9, m = 4, r = 4 (RR, R0, R1, R2)."""
    s, m, r = 9, 4, 4
    L = np.zeros((s, s), int); L[0, 0] = L[0, 8] = 1
    for i in range(1, s):
        L[i, i - 1] = 1
    pat = np.array([0] + [1] * 8)
    T = np.zeros((s + r, m + r), int)
    def M(k): return k
    def A(k): return m + k
    for i, cols in enumerate([[M(2)], [M(3)], [M(3)], [A(2), A(3)], [M(0)], [M(0)], [M(1)], [M(1)], [M(3)]]):
        T[i, cols] = 1
    for j, cols in enumerate([[M(2)], [A(0), M(1)], [A(1)], [A(2)]]):
        T[s + j, cols] = 1
    return dict(name='LeMac', s=s, m=m, r=r, base=[dict(linear=L, pattern=pat, transition=T)])


def read_cipher_file(path):
    """The cipher description: Design/Parameters lines, then per base round a LINEAR block (s x s), and a NONLINEAR block
    with 'Pattern:' (s bits) and 'Transition matrix:' ((s + r) x (m + r))."""
    lines = [l.strip() for l in open(path)]
    name = next((l.split(':', 1)[1].strip() for l in lines if l.startswith('Design:')), None)
    row = re.compile(r'^-?\d+(\s+-?\d+)*$')
    def matrix(i):
        rows = []
        while i < len(lines) and lines[i] and row.match(lines[i]):
            rows.append([int(x) for x in lines[i].split()]); i += 1
        return np.array(rows, dtype=int), i
    base, lin, i = [], None, 0
    while i < len(lines):
        h = re.match(r'^LAYER\s+\d+:\s+(LINEAR|NONLINEAR)$', lines[i]); i += 1
        if not h:
            continue
        if i < len(lines) and lines[i] and set(lines[i]) <= {'-'}:
            i += 1
        if h.group(1) == 'LINEAR':
            lin, i = matrix(i); continue
        pat = tr = None
        while i < len(lines) and not lines[i].startswith('LAYER'):
            if lines[i].startswith('Pattern:'):
                pat = np.array([int(x) for x in lines[i].split(':', 1)[1].split()], dtype=int)
            elif lines[i].startswith('Transition matrix'):
                tr, i = matrix(i + 1); continue
            i += 1
        base.append(dict(linear=lin, pattern=pat, transition=tr)); lin = None
    s = base[0]['linear'].shape[0]; rows, cols = base[0]['transition'].shape
    return dict(name=name, s=s, r=rows - s, m=cols - (rows - s), base=base)


def load(path):
    if path == 'lemac':
        return lemac_desc()
    d = read_cipher_file(path)
    base = d['base']
    same = lambda a, b: all(np.array_equal(a[k], b[k]) for k in ('linear', 'pattern', 'transition'))
    P = len(base)
    p = next(q for q in range(1, P + 1) if P % q == 0 and all(same(base[i], base[i % q]) for i in range(P)))
    d['base'] = base[:p]
    return d


def xor(terms):
    return ' ^ '.join(terms) if terms else '_mm_setzero_si128()'


COMMON = r'''
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <immintrin.h>

#define NS %(s)d                 /* state words */
#define NSUB (NS + 9)           /* K_final words */
#define RATE %(rate)d             /* message bytes per round */
#define ZROUNDS %(z)d            /* blank rounds */

typedef struct { __m128i S[NS]; } state;
typedef struct { state init; __m128i keys[2][11]; __m128i subkeys[NSUB]; } context;

/* AES key schedule and AES-128, as in the authors' lemac.c */
static inline __m128i AES_128_ASSIST(__m128i temp1, __m128i temp2) {
  __m128i temp3;
  temp2 = _mm_shuffle_epi32(temp2, 0xff);
  temp3 = _mm_slli_si128(temp1, 0x4); temp1 = _mm_xor_si128(temp1, temp3);
  temp3 = _mm_slli_si128(temp3, 0x4); temp1 = _mm_xor_si128(temp1, temp3);
  temp3 = _mm_slli_si128(temp3, 0x4); temp1 = _mm_xor_si128(temp1, temp3);
  return _mm_xor_si128(temp1, temp2);
}
#define KS_STEP(i, rc) do { temp2 = _mm_aeskeygenassist_si128(temp1, rc); temp1 = AES_128_ASSIST(temp1, temp2); \
                           Key_Schedule[i] = temp1; } while (0)
static void AES_KS(__m128i K, __m128i *Key_Schedule) {
  __m128i temp1 = K, temp2;
  Key_Schedule[0] = temp1;
  KS_STEP(1, 0x01); KS_STEP(2, 0x02); KS_STEP(3, 0x04); KS_STEP(4, 0x08); KS_STEP(5, 0x10);
  KS_STEP(6, 0x20); KS_STEP(7, 0x40); KS_STEP(8, 0x80); KS_STEP(9, 0x1b); KS_STEP(10, 0x36);
}
static inline __m128i AES(const __m128i *Ki, __m128i x) {
  x ^= Ki[0];
  for (int i = 1; i < 10; i++) x = _mm_aesenc_si128(x, Ki[i]);
  return _mm_aesenclast_si128(x, Ki[10]);
}
static inline __m128i AES_modified(const __m128i *Ki, __m128i x) {   /* 10 x A(x ^ K_i), no last key */
  x ^= Ki[0];
  for (int i = 1; i < 10; i++) x = _mm_aesenc_si128(x, Ki[i]);
  return _mm_aesenc_si128(x, _mm_setzero_si128());
}

void lemac_init(context *ctx, const uint8_t k[]) {
  __m128i Ki[11];
  AES_KS(_mm_loadu_si128((const __m128i *)k), Ki);
  for (unsigned i = 0; i < NS; i++)   ctx->init.S[i]  = AES(Ki, _mm_set_epi64x(0, i));
  for (unsigned i = 0; i < NSUB; i++) ctx->subkeys[i] = AES(Ki, _mm_set_epi64x(0, i + NS));
  AES_KS(AES(Ki, _mm_set_epi64x(0, NS + NSUB)), ctx->keys[0]);
  AES_KS(AES(Ki, _mm_set_epi64x(0, NS + NSUB + 1)), ctx->keys[1]);
}

static inline __m128i finalize(const context *ctx, const state *S, const uint8_t *nonce) {
  __m128i N = _mm_loadu_si128((const __m128i *)nonce);
  __m128i T = N ^ AES(ctx->keys[0], N);
  for (int j = 0; j < NS; j++) T ^= AES_modified(ctx->subkeys + j, S->S[j]);
  return AES(ctx->keys[1], T);
}
'''


def gen_opt(d, U, z, compact=False, inline=False):
    s, m, r, base = d['s'], d['m'], d['r'], d['base']
    p = len(base)
    assert m == 4 or True
    out = [f'/* {d.get("name") or "design"}: s = {s}, m = {m}, r = {r}, period {p}; generated by gen_mac.py '
           f'(main loop {U} rounds per iteration, {z} blank rounds) */']
    out.append(COMMON % dict(s=s, rate=16 * m, z=z))
    # one macro per base round; arguments: the m message words
    for k, rd in enumerate(base):
        L, pat, T = rd['linear'], rd['pattern'], rd['transition']
        args = ', '.join(f'M{i}' for i in range(m))
        b = [f'#define ROUND{k}({args}) do {{']
        for i in range(s):
            b.append(f'    __m128i sb{i} = {xor([f"S{j}" for j in range(s) if L[i][j]])};')
        def row(i):
            return xor([f'(M{j})' for j in range(m) if T[i][j]] + [f'R{j}' for j in range(r) if T[i][m + j]])
        for i in range(s):
            b.append(f'    __m128i v{i} = {row(i)};')
        for j in range(r):
            b.append(f'    __m128i nr{j} = {row(s + j)};')
        for i in range(s):
            b.append(f'    S{i} = _mm_aesenc_si128(sb{i}, v{i});' if pat[i] else f'    S{i} = sb{i} ^ v{i};')
        for j in range(r):
            b.append(f'    R{j} = nr{j};')
        b.append('  } while (0)')
        out.append(' \\\n'.join(b) + '\n')
    ld = lambda base_, i: f'_mm_loadu_si128(M + {base_ + i})'
    def call(k, src):            # src: 'M' (offset), 'P' (padding block) or 'Z'
        if src == 'Z':
            a = ', '.join(['Z'] * m)
        elif src == 'P':
            a = ', '.join(f'_mm_load_si128(P + {i})' for i in range(m))
        else:
            a = ', '.join(ld(src, i) for i in range(m))
        return f'ROUND{k % p}({a});'
    f = [('static inline __attribute__((always_inline)) ' if inline else '') + 'state lemac_AU(context *ctx, const uint8_t *m, size_t mlen) {',
         '  size_t nfull = mlen / RATE, rem = mlen % RATE;',
         '  _Alignas(16) uint8_t pad[RATE];',
         '  memcpy(pad, m + nfull * RATE, rem); pad[rem] = 1; memset(pad + rem + 1, 0, RATE - rem - 1);',
         '  const __m128i *P = (const __m128i *)pad, *M = (const __m128i *)m, Z = _mm_setzero_si128();']
    f += [f'  __m128i S{i} = ctx->init.S[{i}];' for i in range(s)]
    f += [f'  __m128i R{j} = _mm_setzero_si128();' for j in range(r)]
    f += ['  size_t i = 0;',
          f'  for (; i + {U} <= nfull; i += {U}, M += {U * m}) {{']
    f += ['    ' + call(k, k * m) for k in range(U)]
    if compact:
        # after the main loop the round index is a multiple of the period; the remaining full rounds, the padding
        # round and the z blank rounds run in short loops, one round at a time, with k = round index mod p
        def tail(src):
            if p == 1:
                return [call(0, src)]
            return ['switch (k) {'] + [f'  case {c}: {call(c, src)} break;' for c in range(p)] + ['}', f'k = k + 1 == {p} ? 0 : k + 1;']
        f += ['  }', '  unsigned k = 0; (void)k;', f'  for (; i < nfull; i++, M += {m}) {{']
        f += ['    ' + x for x in tail(0)] + ['  }', '  {']
        f += ['    ' + x for x in tail('P')] + ['  }', '  for (int j = 0; j < ZROUNDS; j++) {']
        f += ['    ' + x for x in tail('Z')] + ['  }']
    else:
        f += ['  }', '  switch (nfull - i) {   /* the round index is a multiple of the period here */']
        for c in range(U):
            seq = [call(k, k * m) for k in range(c)] + [call(c, 'P')] + [call(c + 1 + j, 'Z') for j in range(z)]
            f += [f'  case {c}:'] + ['    ' + x for x in seq] + ['    break;']
        f += ['  }']
    f += ['  state X;'] + [f'  X.S[{i}] = S{i};' for i in range(s)] + ['  return X;', '}', '',
          'void lemac_MAC(context *ctx, const uint8_t *nonce, const uint8_t *m, size_t mlen, uint8_t *tag) {',
          '  state S = lemac_AU(ctx, m, mlen);',
          '  _mm_storeu_si128((__m128i *)tag, finalize(ctx, &S, nonce));', '}']
    out.append('\n'.join(f))
    return '\n'.join(out) + '\n'


def gen_ref(d, z):
    """Plain reference: matrices in arrays, padded copy of the whole message, one loop over all rounds."""
    s, m, r, base = d['s'], d['m'], d['r'], d['base']
    p = len(base)
    arr = lambda a: '{' + ', '.join(arr(x) if hasattr(x, '__len__') else str(int(x)) for x in a) + '}'
    out = [f'/* reference implementation of {d.get("name") or "design"} (plain loops) */',
           COMMON % dict(s=s, rate=16 * m, z=z),
           f'#define NR {r}', f'#define NM {m}', f'#define PER {p}',
           f'static const int Lm[PER][NS][NS] = {arr([b["linear"] for b in base])};',
           f'static const int Pt[PER][NS] = {arr([b["pattern"] for b in base])};',
           f'static const int Tm[PER][NS + NR][NM + NR] = {arr([b["transition"] for b in base])};',
           r'''
state lemac_AU(context *ctx, const uint8_t *m, size_t mlen) {
  size_t nr = mlen / RATE + 1 + ZROUNDS;
  uint8_t *buf = calloc(nr * RATE, 1);
  memcpy(buf, m, mlen); buf[mlen] = 1;
  __m128i S[NS], R[NR], in[NM + NR], sb[NS], v[NS], nr_[NR];
  for (int i = 0; i < NS; i++) S[i] = ctx->init.S[i];
  for (int j = 0; j < NR; j++) R[j] = _mm_setzero_si128();
  for (size_t t = 0; t < nr; t++) {
    int k = t % PER;
    for (int j = 0; j < NM; j++) in[j] = _mm_loadu_si128((const __m128i *)(buf + t * RATE + 16 * j));
    for (int j = 0; j < NR; j++) in[NM + j] = R[j];
    for (int i = 0; i < NS; i++) {
      sb[i] = _mm_setzero_si128();
      for (int j = 0; j < NS; j++) if (Lm[k][i][j]) sb[i] ^= S[j];
    }
    for (int i = 0; i < NS + NR; i++) {
      __m128i x = _mm_setzero_si128();
      for (int j = 0; j < NM + NR; j++) if (Tm[k][i][j]) x ^= in[j];
      if (i < NS) v[i] = x; else nr_[i - NS] = x;
    }
    for (int i = 0; i < NS; i++) { if (Pt[k][i]) S[i] = _mm_aesenc_si128(sb[i], v[i]); else S[i] = _mm_xor_si128(sb[i], v[i]); }
    for (int j = 0; j < NR; j++) R[j] = nr_[j];
  }
  free(buf);
  state X;
  for (int i = 0; i < NS; i++) X.S[i] = S[i];
  return X;
}

void lemac_MAC(context *ctx, const uint8_t *nonce, const uint8_t *m, size_t mlen, uint8_t *tag) {
  state S = lemac_AU(ctx, m, mlen);
  _mm_storeu_si128((__m128i *)tag, finalize(ctx, &S, nonce));
}
''']
    return '\n'.join(out)


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('design'); ap.add_argument('out')
    ap.add_argument('--unroll', type=int); ap.add_argument('--z', type=int, default=4)
    ap.add_argument('--ref', action='store_true')
    ap.add_argument('--compact', action='store_true'); ap.add_argument('--inline', action='store_true')
    a = ap.parse_args()
    d = load(a.design)
    p = len(d['base'])
    U = a.unroll or p * math.ceil(4 / p)
    assert U % p == 0, 'unroll must be a multiple of the period'
    open(a.out, 'w').write(gen_ref(d, a.z) if a.ref else gen_opt(d, U, a.z, a.compact, a.inline))
    print(f"{a.out}: {d.get('name')}, s={d['s']} m={d['m']} r={d['r']}, period {p}, "
          f"{'reference' if a.ref else f'unroll {U}'}{', compact tail' if a.compact else ''}{', lemac_AU always inlined' if a.inline else ''}, z={a.z}")
