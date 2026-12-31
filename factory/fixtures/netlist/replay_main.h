// The rest of replay.h, after the generated design: it needs settle(), clock_edge() and the lists of nets.
//
// usage: replay DUMP.vcd NOTES.txt    prints one line for each copy, and then `complete`
static const char *const PINS[] = {"uo_out", "uio_out", "uio_oe"};
static const char *const INPUTS[] = {"rst_n", "ena", "ui_in", "uio_in"};

static void fail(const std::string &why) { printf("failed: %s\n", why.c_str()); exit(3); }

struct Signal { std::string value; bool changed; };

int main(int argc, char **argv) {
  if (argc != 3) fail("usage");
  // What a flip-flop saw at the clock edges, as Icarus wrote it down: "sampled TIME BITS", whenever it changed.
  std::ifstream log(argv[2]);
  // Also each change of rst_n, "reset TIME", and each second change of clk at one time, "pulse TIME".
  std::vector<std::pair<uint64_t, std::string>> sampled;
  std::vector<uint64_t> resets, pulses;
  for (std::string line, word, bits; std::getline(log, line);) {
    std::istringstream part(line);
    uint64_t when;
    if (line.compare(0, 8, "sampled ") == 0 && part >> word >> when >> bits) sampled.push_back({when, bits});
    if (line.compare(0, 6, "reset ") == 0 && part >> word >> when) resets.push_back(when);
    if (line.compare(0, 6, "pulse ") == 0 && part >> word >> when) pulses.push_back(when);
  }
  if (sampled.empty()) fail("the notes have no sampled inputs");

  std::ifstream dump(argv[1]);
  if (!dump) fail("no dump");
  std::map<std::string, std::string> names;  // code in the dump -> signal
  std::map<std::string, Signal> now;
  std::map<std::string, int> width = {{"clk", 1}, {"rst_n", 1}, {"ena", 1}, {"ui_in", 8}, {"uio_in", 8}, {"uo_out", 8}, {"uio_out", 8}, {"uio_oe", 8}};
  std::string line;
  while (std::getline(dump, line) && line.find("$enddefinitions") == std::string::npos) {
    std::istringstream part(line);
    std::string var, type, bits, code, name;
    if (part >> var >> type >> bits >> code >> name && var == "$var" && width.count(name)) {
      if (now.count(name) || std::stoi(bits) != width[name]) fail("the dump declares " + name + " in another way");
      names[code] = name;
      now[name] = {std::string(width[name], 'x'), false};
    }
  }
  if (now.size() != width.size()) fail("a signal is missing in the dump");

  for (int i = 0; i < NETS; i++) set(i, 0, 0);
  Z[0] = ALL;
  O[1] = ALL;
  active = COPIES & ~UNSURE;
  struct End { const char *what; uint64_t time; std::string pin; } ends[64];
  for (End &end : ends) end = {"unknown", 0, "mutant"};
  uint64_t time = 0, last = 0, edges = 0;
  size_t next = 0, reset = 0, pulse = 0;
  bool started = false;

  auto apply_inputs = [&] {
    int k = 0;
    for (const char *name : INPUTS) {
      const std::string &v = now[name].value;
      for (size_t i = 0; i < v.size(); i++, k++)
        if (INPUT_NETS[k] >= 0) set(INPUT_NETS[k], v[i] == '1' ? ALL : 0, v[i] == '0' ? ALL : 0);
    }
  };
  auto drop = [&](U copies, const char *what, const std::string &pin) {
    for (copies &= active; copies; copies &= copies - 1) {
      int c = __builtin_ctzll(copies);
      ends[c] = {what, time, pin};
      active &= ~((U)1 << c);
    }
    if (!(active & 1)) {  // the design itself does not follow its own dump: nothing can be said about anybody else
      while (active) { int c = __builtin_ctzll(active); ends[c] = {"unknown", time, "design"}; active &= active - 1; }
    }
  };
  std::string was_rst = "x", held, was_clk = "x";  // held: what a flip-flop sees at an edge: the inputs before this time step
  auto step = [&] {                 // everything that the dump says about one time is in `now`
    const std::string &clk = now["clk"].value;
    bool edge = false;
    U twice = 0;
    if (clk == "x" || clk == "z") return drop(ALL, "unknown", "clk");
    // At the start all registers are unknown, so a pulse there does no harm. A reset must have been seen, though.
    int changes = 0, expected = now["rst_n"].value != was_rst;
    for (; reset < resets.size() && resets[reset] <= time; reset++) changes++;
    if (started ? changes != expected : changes < expected) return drop(ALL, "unknown", "rst_n");
    was_rst = now["rst_n"].value;
    for (; pulse < pulses.size() && pulses[pulse] <= time; pulse++) if (started) return drop(ALL, "unknown", "clk");
    if (!started) started = true;  // an edge at the very start is left out: registers stay unknown, which claims nothing
    else if ((edge = clk == "1" && was_clk == "0")) {
      while (next < sampled.size() && sampled[next].first <= time) next++;
      // The dump has only the last value of a time step. If a flip-flop saw another one, do not guess.
      if (!next || sampled[next - 1].second != held) return drop(ALL, "unknown", "inputs");
      clock_edge();
      edges++;
    }
    was_clk = clk;
    held.clear();
    for (const char *name : INPUTS) held += now[name].value;
    apply_inputs();
    if (!settle(edge, twice)) return drop(ALL, "unknown", "reset");
    drop(twice, "unknown", "pulse");
    int k = 0;
    for (const char *name : PINS) {
      const std::string &v = now[name].value;
      for (int i = 0; i < 8; i++, k++) {
        int net = PIN_NETS[k];
        U same = v[i] == '1' ? O[net] : v[i] == '0' ? Z[net] : 0, other = v[i] == '1' ? Z[net] : v[i] == '0' ? O[net] : 0;
        if (v[i] == 'x' && edges) other = O[net] | Z[net];  // a value that is known here and not in Icarus is another one
        if (U wrong = active & ~same) {
          std::string pin = std::string(name) + "[" + std::to_string(7 - i) + "]";
          drop(wrong & other, "differs", pin);
          drop(wrong & ~other, "unknown", pin);
        }
      }
    }
  };

  bool any = false;
  while (active && std::getline(dump, line)) {
    if (line.empty() || line[0] == '$') continue;
    if (line[0] == '#') {
      if (any) step();
      any = true;
      last = time = std::stoull(line.substr(1));
      continue;
    }
    std::string value, code;
    if (line[0] == 'b' || line[0] == 'B') {
      size_t space = line.find(' ');
      value = line.substr(1, space - 1);
      code = line.substr(space + 1);
    } else {
      value = line.substr(0, 1);
      code = line.substr(1);
    }
    auto found = names.find(code);
    if (found == names.end()) continue;
    size_t bits = width[found->second];
    if (value.size() > bits) fail("a value is too long");
    value.insert(0, bits - value.size(), value[0] == '1' ? '0' : value[0]);  // a dump leaves out leading zeros
    now[found->second].value = value;
  }
  if (active && any) step();
  for (int c = 0; c < 64; c++)
    if ((COPIES >> c) & 1) {
      if ((active >> c) & 1) printf("copy %d same\n", c);
      else printf("copy %d %s %llu %s\n", c, ends[c].what, (unsigned long long)ends[c].time, ends[c].pin.c_str());
    }
  printf("complete %llu %llu\n", (unsigned long long)edges, (unsigned long long)last);
  return 0;
}
