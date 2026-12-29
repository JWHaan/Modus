"""Certificate resource inventory and exact UART replay comparison."""
import json
import re
from itertools import combinations
from pathlib import Path

from factory import env
from factory.evidence import certificate

# Shared data allocations in docs/writeup/guide.md. Other current programs use no LD or ST.
DATA = {"uart": (0, 17), "spi": (1, 4), "recorder": (22, 255)}
UNKNOWN = "unknown"  # the program uses data memory, but nothing here says which words


def resources(root):
    rows = {}
    for path in sorted((root / "programs").glob("*.asm")):
        c = certificate(path)
        events = [e for t in c["threads"] for e in t["events"]]
        if not events:
            raise env.ToolError(f"no timing events in {path.name}")
        data = DATA.get(path.stem)
        if not data and re.search(r"\b(?:LD|ST)\s", "\n".join(s.split(";")[0] for s in path.read_text().splitlines()), re.I):
            data = UNKNOWN
        rows[path.stem] = {
            "words": c["words"], "range": [c["base"], c["base"] + c["words"] - 1],
            "threads": sorted({t["thread"] for t in c["threads"]}),
            "outputs": sorted({pin for t in c["threads"] for pin in t["pins"]}),
            "data": data, "minimum_spare_cycles": min(e["spare_cycles"] for e in events),
            "clock_hz": c["clock_hz"], "scenarios": [],
        }
    for path in sorted((root / "test/scenarios").glob("*.yaml")):
        scenario = env.load_yaml(path)
        image = scenario.get("program")
        if image and image.startswith("programs/") and Path(image).stem in rows:
            rows[Path(image).stem]["scenarios"].append(path.stem)
    return rows


def conflicts(a, b):
    causes = []
    for key in ("threads", "outputs"):
        if set(a[key]) & set(b[key]):
            causes.append(key)
    for key in ("range", "data"):
        x, y = a[key], b[key]
        if UNKNOWN in (x, y):
            if x and y:  # a program without LD and ST cannot collide with it
                causes.append("possibly data words, allocation unknown")
        elif x and y and max(x[0], y[0]) <= min(x[1], y[1]):
            causes.append("program words" if key == "range" else "data words")
    return causes


def command(args):
    rows = resources(env.REPO)
    if len(set(args.names)) != len(args.names) or not set(args.names) <= set(rows):
        raise env.ToolError("choose distinct program names from " + ", ".join(rows))
    chosen = {n: rows[n] for n in args.names} if args.names else rows
    pairs = {f"{a}+{b}": conflicts(rows[a], rows[b]) for a, b in combinations(args.names, 2)}
    if args.json:
        print(json.dumps({"programs": chosen, "conflicts": pairs}, indent=2))
    else:
        print("Program         Words    Addresses   Threads   Spare cycles   Driven pins")
        for name, row in chosen.items():
            lo, hi = row["range"]
            print(f"{name:15} {row['words']:4}     {lo:3}–{hi:<3}     {str(row['threads']):10}"
                  f"{row['minimum_spare_cycles']:6}        {', '.join(row['outputs']) or '-'}")
            if row["data"] == UNKNOWN:
                print(f"{name:15} uses data memory, but its words are unknown: a possible conflict with every program that uses it too")
        for pair, issues in pairs.items():
            print(pair, ", ".join(issues) or "no static conflicts found")
        print("Static allocations only. Use campaign concurrency to compare UART waveforms.")
    return int(any(pairs.values()))


def control(root, out):
    """Give the existing UART-only bench the stimulus and expected echo of the concurrent bench."""
    import yaml
    folder = root / "test/scenarios"
    solo = env.load_yaml(folder / "w12_uart_115200.yaml")
    pair = env.load_yaml(folder / "w13_onewire_beside_uart.yaml")
    solo["name"] = "uart_control"
    solo["max_cycles"] = pair["max_cycles"]
    solo["peers"] = [next(p for p in pair["peers"] if p["kind"] == "uart_sender")]
    solo["checks"][0] = next(c for c in pair["checks"] if c["protocol"] == "uart")
    path = out / "uart_control.yaml"
    path.write_text(yaml.safe_dump(solo))
    return [str(path), "test/scenarios/w13_onewire_beside_uart.yaml"]


def compare(folder):
    from oracle.trace import PinTrace
    traces = [PinTrace.from_vcd(folder / f"run{i}/dump.vcd") for i in range(2)]
    counts = {}
    for pin in ("ui_in[3]", "uo_out[4]"):
        edges = []
        for trace in traces:
            start = trace.levels("rst_n").index("1")
            edges.append([(e.cycle - start, e.new) for e in trace.edges(pin) if e.cycle > start])
        if not edges[0] or edges[0] != edges[1]:
            raise env.ToolError(f"missing or different edges on {pin}")
        counts[pin] = len(edges[0])
    return counts
