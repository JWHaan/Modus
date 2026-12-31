"""Build a static Pages tree from the checked-in demo and a Tiny Tapeout run."""
import json
import shutil
import sys
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

SITE = Path(__file__).resolve().parents[1]
ROOT = SITE.parent


def build(layout: Path, output: Path, run: str) -> None:
    chip = layout / "tt_submission/tt_submission"
    provenance = json.loads((chip / "commit_id.json").read_text())
    url = f"https://github.com/JWHaan/Modus/actions/runs/{run}"
    if not run.isdecimal() or provenance["workflow_url"] != url:
        raise ValueError("Unexpected submission origin")
    if json.loads((chip / "pdk.json").read_text())["PDK"] != "ihp-sg13cmos5l":
        raise ValueError("Unexpected PDK for the 3D viewer")

    output.mkdir()
    for ext in ("oas", "gds"):
        shutil.copyfile(chip / f"tt_um_jwhaan_modus.{ext}", output / f"tinytapeout.{ext}")
    shutil.copyfile(layout / "gds_render/gds_render.png", output / "gds_render.png")
    for name in ("layout.png", "simulator.png"):
        shutil.copyfile(ROOT / "docs/images" / name, output / name)
    home = (SITE / "home.html").read_text().replace("{{BUILD_URL}}", url)
    (output / "index.html").write_text(home)

    # Only browser runtime files and notices belong in the offline package.
    play = output / "play"
    play.mkdir()
    for name in ("index.html", "style.css"):
        shutil.copyfile(SITE / name, play / name)
    for name in ("LICENSE", "THIRD_PARTY.md"):
        shutil.copyfile(ROOT / name, play / name)
    for folder in ("gen", "js"):
        (play / folder).mkdir()
        for source in (SITE / folder).glob("*.js"):
            shutil.copyfile(source, play / folder / source.name)
    shutil.copyfile(SITE / "gen/rust-licences.txt", play / "gen/rust-licences.txt")
    with ZipFile(output / "Modus-offline.zip", "w", ZIP_DEFLATED) as archive:
        for path in sorted(play.rglob("*")):
            if path.is_file():
                archive.write(path, Path("Modus") / path.relative_to(play))


if __name__ == "__main__":
    build(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])
