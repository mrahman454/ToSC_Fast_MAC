/* Print tags for deterministic pseudo-random keys, nonces and messages of many lengths; IMPL is a lemac.c-style
   implementation (context, lemac_init, lemac_MAC). */
#include <stdint.h>
#include <stdio.h>
#include IMPL
static uint64_t st = 0x0123456789abcdefULL;
static uint64_t next(void) { uint64_t z = (st += 0x9e3779b97f4a7c15ULL); z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ULL;
                             z = (z ^ (z >> 27)) * 0x94d049bb133111ebULL; return z ^ (z >> 31); }
static void fill(uint8_t *b, size_t n) { for (size_t i = 0; i < n; i++) b[i] = next() & 0xff; }
int main(void) {
  static uint8_t M[70000];
  uint8_t K[16], N[16], T[16];
  size_t lens[600]; int n = 0;
  for (size_t l = 0; l <= 520; l++) lens[n++] = l;
  size_t big[] = {1023, 1024, 1025, 4096, 16383, 16384, 16385, 65535, 65536, 65537, 69999};
  for (unsigned i = 0; i < sizeof big / sizeof *big; i++) lens[n++] = big[i];
  for (int t = 0; t < n; t++) {
    fill(K, 16); fill(N, 16); fill(M, lens[t]);
    context ctx; lemac_init(&ctx, K);
    lemac_MAC(&ctx, N, M, lens[t], T);
    printf("%zu ", lens[t]); for (int i = 0; i < 16; i++) printf("%02x", T[i]); printf("\n");
  }
  return 0;
}
