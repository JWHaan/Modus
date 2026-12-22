import subprocess
from pathlib import Path

import pytest

from oracle.trace import Edge, PinTrace, TraceError
from oracle.wavegen import uart, write_vcd

SUITE = Path(__file__).parents[2] / ".tools" / "oss-cad-suite"

HEADER = """$date
\tToday
$end
$version
\tIcarus Verilog
$end
$timescale
\t1ps
$end
$scope module tb $end
$var reg 1 ! clk $end
$var reg 1 " rst_n $end
$var wire 8 # uo_out [7:0] $end
$var wire 8 $ pad [7:0] $end
$scope module dut $end
$var reg 1 % clk $end
$var wire 8 # uo_out [7:0] $end
$var reg 4 & count [3:0] $end
$upscope $end
$upscope $end
$enddefinitions $end
"""

BODY = """$comment Show the parameter values. $end
$dumpall
$end
#0
$dumpvars
0!
0"
bx #
bz $
b1 &
$end
#10
1!
b1 #
#20
0!
1"
#30
1!
b1x #
bz1 $
#40
0!
#50
1!
b10000000 #
#60
0!
#70
1!
"""


def read(tmp_path, text, **options):
    path = tmp_path / "dump.vcd"
    path.write_text(text)
    return PinTrace.from_vcd(path, **options)


def every_bit(trace, name, cycle):
    return "".join(trace.level(f"{name}[{i}]", cycle) for i in range(7, -1, -1))


def test_sampling_and_extension(tmp_path):
    t = read(tmp_path, HEADER + BODY)
    assert t.n_cycles == 3  # rising edges at 10, 30, 50 and 70
    assert every_bit(t, "uo_out", 0) == "00000001"  # 1 is extended with 0
    assert every_bit(t, "uo_out", 1) == "0000001x"
    assert every_bit(t, "uo_out", 2) == "10000000"
    assert every_bit(t, "uio", 0) == "zzzzzzzz"  # uio reads pad
    assert every_bit(t, "uio", 1) == "zzzzzzz1"
    assert t.levels("rst_n") == "111"  # rises inside cycle 0, settled before the next edge
    assert t.glitches("rst_n") == [0]  # not at a clock edge
    assert t.edges("uo_out[7]") == [Edge(2, "0", "1")]
    assert t.timescale_s == 1e-12


def test_all_x_vector_extends_with_x(tmp_path):
    t = read(tmp_path, HEADER + BODY.replace("b1 #", "bx0 #"))
    assert every_bit(t, "uo_out", 0) == "xxxxxxx0"


def test_scopes_and_selection(tmp_path):
    t = read(tmp_path, HEADER + BODY)
    assert "count[0]" not in t and "uo_out[0]" in t
    t = read(tmp_path, HEADER + BODY, signals=["dut.count", "rst_n"])
    assert t.level("dut.count[0]", 0) == "1" and "uo_out[0]" not in t
    top = HEADER.replace("$scope module tb $end", "$scope module TOP $end\n$scope module tb $end")
    top = top.replace("$enddefinitions", "$upscope $end\n$enddefinitions")
    assert read(tmp_path, top + BODY).n_cycles == 3
    with pytest.raises(TraceError, match="not in the VCD"):
        read(tmp_path, HEADER + BODY, signals=["uio_oe"])
    with pytest.raises(TraceError, match="clock"):
        read(tmp_path, HEADER + BODY, clock="bench.clk")


@pytest.mark.parametrize("declaration", [
    "$var wire 8 # uo_out[7:0] $end", "$var wire 8 # uo_out $end", "$var wire 8 # uo_out [7:0] $end"])
def test_vector_declarations(tmp_path, declaration):
    t = read(tmp_path, HEADER.replace("$var wire 8 # uo_out [7:0] $end", declaration, 1) + BODY)
    assert every_bit(t, "uo_out", 2) == "10000000"


def test_bit_by_bit_and_ascending_vectors(tmp_path):
    head = HEADER.replace("$var wire 8 $ pad [7:0] $end", "$var wire 1 $ pad [3] $end")
    t = read(tmp_path, head + BODY.replace("bz $", "0$").replace("bz1 $", "1$"))
    assert t.levels("uio[3]") == "011" and "uio[0]" not in t
    head = HEADER.replace("uo_out [7:0]", "uo_out [0:7]")
    assert read(tmp_path, head + BODY).level("uo_out[0]", 2) == "1"


def clocked(events):
    """Ten cycles of 10 ns with rising edges at 5, 15, 25 ...; events are (time, line)."""
    lines = {t: ["1!" if t % 10 == 5 else "0!"] for t in range(0, 110, 5)}
    lines[0] += ['1"', "b0 #", "b0 $"]
    for t, line in events:
        lines.setdefault(t, []).append(line)
    return HEADER + "".join(f"#{t}\n" + "\n".join(lines[t]) + "\n" for t in sorted(lines))


def test_only_the_last_value_at_a_time_counts(tmp_path):
    t = read(tmp_path, clocked([(25, "b1 #"), (25, "b0 #"), (25, "b1 #"), (45, "b0 #"), (45, "b1 #")]))
    assert t.levels("uo_out[0]") == "0011111111" and t.glitches("uo_out[0]") == []


def test_glitches(tmp_path):
    t = read(tmp_path, clocked([(25, "b1 #"), (27, "b0 #"), (42, "b11 #"), (72, "b10 #"), (73, "b11 #")]))
    assert t.levels("uo_out[0]") == "0001111111"
    assert t.glitches("uo_out[0]") == [2, 3, 6]  # pulse; late change; pulse that returns
    assert t.glitches("uo_out[1]") == [3]
    assert t.glitches("uo_out[2]") == []


def test_output_delay_allows_one_early_change_only(tmp_path):
    # Cycle n starts at 5 + 10 n; timestamps are in ps.
    t = read(tmp_path, clocked([(27, "b1 #"), (38, "b0 #"), (46, "b1 #"), (47, "b0 #"), (55, "b1 #"), (56, "b0 #")]))
    assert t.glitches("uo_out[0]") == [2, 3, 4, 5]
    assert t.glitches("uo_out[0]", 0.002) == [3, 4, 5]
    assert t.glitches("uo_out[0]", 0.003) == [4, 5] == t.glitches("uo_out[0]", 0.009)
    assert t.head(5).glitches("uo_out[0]", 0.003) == [4]
    assert t.shortest_period_ns() == pytest.approx(0.01)
    assert PinTrace.from_levels({"rst_n": [1, 1]}).glitches("rst_n", 1) == []


def test_clock_check_looks_at_every_period(tmp_path):
    def clock(times, scale="1ps"):
        body = "#0\n0!\n1\"\n" + "".join(f"#{t}\n1!\n#{t + 1}\n0!\n" for t in times)
        return read(tmp_path, HEADER.replace("1ps", scale) + body)

    even = [100 + 10_000 * i for i in range(20)]
    clock(even).check_clock(100_000_000, 0)
    clock(even).check_clock(100_099_000, 0)
    for hz in (100_200_000, 99_800_000, 50_000_000):
        with pytest.raises(TraceError, match="clock_hz"):
            clock(even).check_clock(hz, 0)
    pause = [t + 5000 * (i > 10) for i, t in enumerate(even)]
    jitter = [t + 20 * (i == 10) for i, t in enumerate(even)]  # right on average
    for times in (pause, jitter):
        with pytest.raises(TraceError, match="clock_hz"):
            clock(times).check_clock(100_000_000, 0)
        clock(times).check_clock(100_000_000, 12)  # only the judged part counts
    rounded = [round(100 + i * 1000 / 60) for i in range(3001)]  # 60 MHz in whole ns
    clock(rounded, "1ns").check_clock(60_000_000, 0)
    with pytest.raises(TraceError):
        clock(rounded, "1ns").check_clock(60_100_000, 0)


BROKEN = {
    "empty": "",
    "not a VCD": "not a vcd",
    "no changes": HEADER,
    "no end of header": HEADER.replace("$enddefinitions $end\n", ""),
    "cut in a timestamp": HEADER + BODY[:-4],
    "cut in a vector": HEADER + BODY + "b1",
    "vector without identifier": HEADER + BODY + "b1\n",
    "scalar without identifier": HEADER + BODY + "1\n",
    "open comment": HEADER + BODY + "$comment oops\n",
    "time runs backwards": HEADER + BODY + "#5\n",
    "bad timestamp": HEADER + BODY + "#abc\n",
    "vector too long": HEADER + BODY + "b111111111 #\n",
    "bad digit": HEADER + BODY + "b2 #\n",
    "junk": HEADER + BODY + "hello\n",
    "clock becomes x": HEADER + BODY + "#80\nx!\n",
    "bad timescale": HEADER.replace("1ps", "3ps") + BODY,
    "width and range disagree": HEADER.replace("wire 8 $", "wire 7 $") + BODY.replace("bz1 $", "bz $"),
    "short $var": HEADER.replace('$var reg 1 " rst_n $end', "$var reg 1 $end") + BODY,
    "bad $scope": HEADER.replace("$scope module dut $end", "$scope dut $end") + BODY,
    "too many $upscope": HEADER.replace("$enddefinitions", "$upscope $end\n$enddefinitions") + BODY,
    "unknown header keyword": HEADER.replace("$version", "$verse") + BODY,
    "junk in the header": HEADER.replace("$version", "junk $version") + BODY,
    "wide clock": HEADER.replace("reg 1 ! clk", "reg 2 ! clk") + BODY,
    "one clock edge": HEADER + "#0\n0!\n#5\n1!\n#9\n0!\n",
    "no clock edge": HEADER + "#0\n0!\n",
    "changes on the last header line": HEADER.replace("$enddefinitions $end\n", "$enddefinitions $end #0\n") + BODY,
    "declared twice": HEADER.replace("$scope module dut $end", "$var wire 1 % rst_n $end\n$scope module dut $end") + BODY,
}


@pytest.mark.parametrize("name", BROKEN)
def test_broken_files_raise(tmp_path, name):
    with pytest.raises(TraceError):
        read(tmp_path, BROKEN[name])


def test_missing_and_binary_files_raise(tmp_path):
    with pytest.raises(TraceError):
        PinTrace.from_vcd(tmp_path / "none.vcd")
    (tmp_path / "binary.vcd").write_bytes(b"\xff\xfe\x00")
    with pytest.raises(TraceError):
        PinTrace.from_vcd(tmp_path / "binary.vcd")


@pytest.mark.parametrize("levels", [
    {}, {"a": []}, {"a": [0, 1], "b": [0]}, {"a": [2]}, {"a": [True]}, {"a": ["01"]}, {"uio[1]": [1], "pad[1]": [1]}])
def test_from_levels_refuses(levels):
    with pytest.raises(TraceError):
        PinTrace.from_levels(levels)


def test_access_outside_the_trace_raises():
    t = PinTrace.from_levels({"rst_n": [0, 1, "x"]})
    assert [t.level("rst_n", i) for i in range(3)] == ["0", "1", "x"]
    for cycle in (-1, 3):
        with pytest.raises(IndexError):
            t.level("rst_n", cycle)
    for read_pin in (t.levels, t.edges, t.glitches):
        with pytest.raises(TraceError):
            read_pin("uo_out[0]")


def test_window(tmp_path):
    t = PinTrace.from_levels({"uo_out[4]": [0, 0, 1, "x", "z", 1], "rst_n": [1] * 6})
    assert t.window(["uo_out[4]", "rst_n"], 2, before=1, after=10).splitlines() == [
        "cycles 1..5, ^ is cycle 2", "uo_out[4]  _-xz-", "rst_n      -----", "            ^"]
    assert "at 25 ns" in read(tmp_path, clocked([]).replace("1ps", "1 ns")).window(["rst_n"], 2)


def test_written_vcd_reads_back(tmp_path):
    levels = uart("uio[3]", [0x35, 0xC2], cycles_per_bit=7)
    write_vcd(tmp_path / "a.vcd", levels)
    back = PinTrace.from_vcd(tmp_path / "a.vcd")
    direct = PinTrace.from_levels(levels)
    for pin in levels:
        assert back.levels(pin) == direct.levels(pin)
        assert back.glitches(pin) == []


def test_icarus_dump_with_zero_time_and_real_glitches(tmp_path):
    (tmp_path / "t.v").write_text("""`timescale 1ns/1ps
module tb;
  reg clk = 0; always #5 clk = ~clk;
  reg [7:0] uo_out = 0; reg [3:0] n = 0;
  reg [7:0] pad;
  always @(posedge clk) begin
    n <= n + 1;
    if (n == 2) begin uo_out[0] = 1; #0 uo_out[0] = 0; #0 uo_out[0] = 1; end
    if (n == 4) begin uo_out[1] <= #1 1; end
    if (n == 5) pad <= 8'b0000_00z1;
  end
  initial begin $dumpfile("t.vcd"); $dumpvars(0, tb); #100 $finish; end
endmodule
""")
    run = lambda *cmd: subprocess.run(cmd, cwd=tmp_path, check=True, timeout=60)  # noqa: E731
    run(SUITE / "bin" / "iverilog", "-g2012", "-o", "t.vvp", "t.v")
    run(SUITE / "bin" / "vvp", "t.vvp")
    t = PinTrace.from_vcd(tmp_path / "t.vcd")
    assert t.n_cycles == 9
    assert t.levels("uo_out[0]") == "001111111" and t.glitches("uo_out[0]") == []
    assert t.levels("uo_out[1]") == "000011111" and t.glitches("uo_out[1]") == [4]
    assert t.glitches("uo_out[1]", 1) == [] and t.glitches("uo_out[1]", 0.999) == [4]
    assert t.levels("uio[1]") == "xxxxxzzzz" and t.levels("uio[0]") == "xxxxx1111"
    assert t.levels("uio[7]") == "xxxxx0000"


def test_200k_cycles(tmp_path):
    n = 200_000
    levels = {"rst_n": [1] * n, **{f"uo_out[{i}]": [(c >> i) & 1 for c in range(n)] for i in range(8)}}
    write_vcd(tmp_path / "big.vcd", levels)
    t = PinTrace.from_vcd(tmp_path / "big.vcd")
    assert t.level("uo_out[7]", n - 1) == str((n - 1) >> 7 & 1)
    assert len(t.edges("uo_out[0]")) == n - 1
