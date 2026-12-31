// The fixed part of the replay that factory/gates/replay.py writes for one design. What it may claim: see there.
//
// One word holds one bit of the design in 64 copies: copy 0 is the design, each other one a mutant. O says in which
// copies the bit is surely 1, Z in which it is surely 0. In neither: the bit is unknown, which claims nothing.
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <map>
#include <sstream>
#include <string>
#include <vector>

typedef uint64_t U;
static const U ALL = ~(U)0;
static U O[NETS], Z[NETS];  // nets 0, 1 and 2 are the constants 0, 1 and unknown
static U active;            // copies that are still followed

static inline void set(int y, U one, U zero) { O[y] = one; Z[y] = zero; }
static inline void mux(int y, int s, int a, int b) {  // where the select is unknown, what both sides agree on
  U one = (Z[s] & O[a]) | (O[s] & O[b]) | (O[a] & O[b]), zero = (Z[s] & Z[a]) | (O[s] & Z[b]) | (Z[a] & Z[b]);
  set(y, one, zero);
}
static inline U known(const int *a, int n) {
  U k = ALL;
  for (int i = 0; i < n; i++) k &= O[a[i]] | Z[a[i]];
  return k;
}
static void all_unknown(const int *y, int n) { for (int i = 0; i < n; i++) set(y[i], 0, 0); }

// Arithmetic and comparisons: one unknown bit anywhere makes the whole result unknown, as in a simulator.
static void add(const int *y, const int *a, const int *b, int n, bool subtract) {
  U k = known(a, n) & known(b, n), carry = subtract ? ALL : 0;
  for (int i = 0; i < n; i++) {
    U p = O[a[i]], q = subtract ? ~O[b[i]] : O[b[i]], sum = p ^ q ^ carry;
    carry = (p & q) | (carry & (p ^ q));
    set(y[i], sum & k, ~sum & k);
  }
}
static void mul(const int *y, const int *a, int na, const int *b, int n) {  // a: the factor with few bits
  U k = known(a, na) & known(b, n), sum[64] = {0};
  for (int j = 0; j < na; j++) {
    U carry = 0;
    for (int i = j; i < n; i++) {
      U p = sum[i], q = O[b[i - j]] & O[a[j]];
      sum[i] = p ^ q ^ carry;
      carry = (p & q) | (carry & (p ^ q));
    }
  }
  for (int i = 0; i < n; i++) set(y[i], sum[i] & k, ~sum[i] & k);
}
static void equal(int y, const int *a, const int *b, int n, bool invert) {
  U k = known(a, n) & known(b, n), same = ALL;
  for (int i = 0; i < n; i++) same &= ~(O[a[i]] ^ O[b[i]]);
  if (invert) same = ~same;
  set(y, same & k, ~same & k);
}
static void less(int y, const int *a, const int *b, int n, bool is_signed, bool or_equal) {
  U k = known(a, n) & known(b, n), r = or_equal ? ALL : 0;
  for (int i = 0; i < n; i++) {
    U p = O[a[i]], q = O[b[i]];
    if (is_signed && i == n - 1) { U t = p; p = q; q = t; }
    r = (~p & q) | (~(p ^ q) & r);
  }
  set(y, r & k, ~r & k);
}

// Calls use(copies, value) for each different value that the copies have on these nets; not for unknown ones.
template <class F> static inline void each_value(const int *a, int n, F use) {
  U rest = active & known(a, n);
  while (rest) {
    int copy = __builtin_ctzll(rest);
    U value = 0, same = rest;
    for (int i = 0; i < n; i++) {
      U bit = (O[a[i]] >> copy) & 1;
      value |= bit << i;
      same &= bit ? O[a[i]] : Z[a[i]];
    }
    rest &= ~same;
    use(same, value);
  }
}
// y = a shifted right by the value of b, or left if b is signed and negative. `filler`: the net that moves in.
static void shift(const int *y, int ny, const int *a, int na, const int *b, int nb, bool is_signed, bool left, int filler) {
  U one[1024], zero[1024];
  for (int i = 0; i < ny; i++) one[i] = zero[i] = 0;
  each_value(b, nb, [&](U copies, U value) {
    int64_t by = is_signed && nb < 64 && (value >> (nb - 1)) ? (int64_t)(value | (ALL << nb)) : (int64_t)value;
    bool far = by > 100000 || by < -100000;
    for (int i = 0; i < ny; i++) {
      int64_t from = left ? i - by : i + by;
      int net = !far && from >= 0 && from < na ? a[from] : filler;
      one[i] |= copies & O[net];
      zero[i] |= copies & Z[net];
    }
  });
  for (int i = 0; i < ny; i++) set(y[i], one[i], zero[i]);
}

struct Memory {
  int size, width;
  std::vector<U> one, zero;
  Memory(int size, int width) : size(size), width(width), one(size * width), zero(size * width) {}
  void read(const int *addr, int bits, U *o, U *z) const {
    for (int i = 0; i < width; i++) o[i] = z[i] = 0;
    each_value(addr, bits, [&](U copies, U at) {
      if (at < (U)size) for (int i = 0; i < width; i++) { o[i] |= copies & one[at * width + i]; z[i] |= copies & zero[at * width + i]; }
    });
  }
  // `sure`: the copies that write bit i, `maybe`: those that write it or not. An unknown address may be any word.
  void write(const int *addr, int bits, const U *sure, const U *maybe, const U *o, const U *z) {
    each_value(addr, bits, [&](U copies, U at) {
      if (at < (U)size) for (int i = 0; i < width; i++) {
        U &p = one[at * width + i], &q = zero[at * width + i], w = copies & sure[i], m = copies & maybe[i];
        p = (p & ~w & ~m) | (w & o[i]) | (m & p & o[i]);
        q = (q & ~w & ~m) | (w & z[i]) | (m & q & z[i]);
      }
    });
    if (U lost = active & ~known(addr, bits))
      for (int i = 0; i < width; i++) if (U gone = lost & (sure[i] | maybe[i]))
        for (int at = 0; at < size; at++) { one[at * width + i] &= ~gone; zero[at * width + i] &= ~gone; }
  }
};

// The macro as in factory/fixtures/macros/model. An unknown write enable counts as "maybe", an unknown address as any.
struct Sram256x16 {
  Memory words{256, 16};
  U o[16], z[16], sure[16], maybe[16], data1[16], data0[16];
  void edge(const int *q, int men, int wen, int ren, const int *addr, const int *din, const int *bm, int dly, int bist) {
    U old1[16], old0[16], ok = O[dly] & Z[bist];
    U write1 = O[men] & O[wen], write0 = Z[men] | Z[wen], read1 = O[men] & O[ren], read0 = Z[men] | Z[ren];
    words.read(addr, 8, old1, old0);
    for (int i = 0; i < 16; i++) {
      int d = din[i], b = bm[i];
      data1[i] = (O[d] & O[b]) | (old1[i] & Z[b]);  // less than the model knows if the mask bit is unknown
      data0[i] = (Z[d] & O[b]) | (old0[i] & Z[b]);
      U new1 = (O[wen] & data1[i]) | (Z[wen] & old1[i]), new0 = (O[wen] & data0[i]) | (Z[wen] & old0[i]);
      U unread = ~read1 & ~read0;
      o[i] = ok & ((read1 & new1) | (read0 & O[q[i]]) | (unread & new1 & O[q[i]]));
      z[i] = ok & ((read1 & new0) | (read0 & Z[q[i]]) | (unread & new0 & Z[q[i]]));
      sure[i] = ok & write1;
      maybe[i] = ~write0 & ~(ok & write1);
    }
    words.write(addr, 8, sure, maybe, data1, data0);
  }
  void commit(const int *q) { for (int i = 0; i < 16; i++) set(q[i], o[i], z[i]); }
};
