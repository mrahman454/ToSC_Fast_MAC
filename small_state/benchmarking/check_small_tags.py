"""Tag check of a small-state implementation made by gen_petitmac.py, against an independent plain reference.

The reference is the authors' Python PetitMac (lemac_petitmac.py of their repository) with the round read from the two
transition matrices, as gen_petitmac.py does: per 16-byte block ROUND_A then ROUND_B, each V = T[0].(M, R),
R' = T[1:6].(M, R) (old R), X' = A(X) ^ V. Everything else (key derivation, padding, finalisation, EWCDM) is the
authors' Python code.
1. The reference with PetitMac's own two rounds must equal the authors' Python PetitMac (40 random lengths).
2. LIB (the generated C, built as a shared library) must equal the reference (105 lengths, 0-96, 127-129, 255-257,
   1000, 1024 bytes; random key, nonce and message).
Usage: python check_small_tags.py AUTHORS_REPO LIB.so ROUND_A ROUND_B
  AUTHORS_REPO: a clone of github.com/AugustinBariant/Implementations_LeMac_PetitMac (commit 6502703);
  ROUND_A/B: 'petitmac_W', 'petitmac_N' or a round file (../designs/*.json).
"""
import ctypes, json, random, sys
from math import ceil

REPO, LIB, A, B = sys.argv[1:5]
sys.path.insert(0, REPO)
from lemac_petitmac import AES, AES_round_no_key, AES_modified, xor_bytes, get_constant, petitmac  # noqa: E402

PM = {'petitmac_W': [[1, 0, 0, 0, 0, 1], [1, 0, 0, 0, 1, 0], [1, 0, 0, 0, 1, 1],
                     [0, 1, 0, 0, 0, 1], [0, 0, 1, 0, 0, 0], [0, 0, 0, 1, 0, 0]],
      'petitmac_N': [[0, 1, 0, 0, 0, 0], [0, 1, 0, 0, 0, 0], [0, 0, 1, 0, 0, 0],
                     [0, 0, 0, 1, 0, 0], [0, 0, 0, 0, 1, 0], [0, 0, 0, 0, 0, 1]]}


def matrix(p):
    if p in PM:
        return PM[p]
    d = json.load(open(p))
    return d.get('round_spec', d)['transition_matrix']


def lin(row, M, R):
    out = [0] * 16
    for c, bit in enumerate(row):
        if bit:
            out = xor_bytes(out, M if c == 0 else R[c - 1])
    return out


def ref_mac(TA, TB, key, nonce, message):
    message = list(message) + [1] + [0] * (16 * ceil((len(message) + 1) / 16) - len(message) - 1)
    X = AES(key).encrypt_block(get_constant(0))
    fk = [AES(key).encrypt_block(get_constant(i)) for i in range(1, 16)]
    R = [[0] * 16 for _ in range(5)]
    for i in range(len(message) // 16):
        M = message[16 * i:16 * i + 16]
        for T in (TA, TB):
            V = lin(T[0], M, R)
            R = [lin(T[1 + j], M, R) for j in range(5)]
            X = xor_bytes(AES_round_no_key(X), V)
    t = xor_bytes(nonce, AES(AES(key).encrypt_block(get_constant(16))).encrypt_block(nonce))
    t = xor_bytes(t, AES_modified(X, fk[:10]))
    for j in range(5):
        t = xor_bytes(t, AES_modified(R[j], fk[j + 1:j + 11]))
    return bytes(AES(AES(key).encrypt_block(get_constant(17))).encrypt_block(t))


def c_mac(lib, k, n, m):
    ctx, tag = ctypes.create_string_buffer(688), ctypes.create_string_buffer(16)
    lib.petitmac_init(ctx, ctypes.create_string_buffer(bytes(k), 16))
    lib.petitmac_MAC(ctx, ctypes.create_string_buffer(bytes(n), 16),
                     ctypes.create_string_buffer(bytes(m), max(1, len(m))), ctypes.c_size_t(len(m)), tag)
    return tag.raw


rnd = random.Random(7)
rb = lambda L: [rnd.randrange(256) for _ in range(L)]
lens = list(range(0, 97)) + [127, 128, 129, 255, 256, 257, 1000, 1024]
bad1 = sum(ref_mac(PM['petitmac_W'], PM['petitmac_N'], k, n, m) != bytes(petitmac(k, n, m))
           for k, n, m in [(rb(16), rb(16), rb(L)) for L in lens[:40]])
print(f'reference vs the authors\' Python PetitMac: 40 lengths, {bad1} differ')
lib, TA, TB = ctypes.cdll.LoadLibrary(LIB), matrix(A), matrix(B)
bad2 = 0
for L in lens:
    k, n, m = rb(16), rb(16), rb(L)
    bad2 += ref_mac(TA, TB, k, n, m) != c_mac(lib, k, n, m)
print(f'{LIB.split("/")[-1]} vs reference: {len(lens)} lengths, {bad2} differ')
sys.exit(1 if bad1 or bad2 else 0)
