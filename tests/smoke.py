"""Run the bundled design in a fresh directory without changing a user board."""
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "scripts" / "kicad.py"
EXAMPLE = ROOT / "references" / "example.json"


def main():
    with tempfile.TemporaryDirectory(prefix="kicad skill ") as tmp:
        folder = Path(tmp)

        def run(action, *args, expected=0):
            out = folder / action
            result = subprocess.run(
                [sys.executable, CLI, action, *args, "--out", out],
                cwd=folder, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                timeout=120,
            )
            if result.returncode != expected:
                raise RuntimeError(f"{action} returned {result.returncode}\n{result.stdout}")
            return next(out.glob("kicad-" + action + "-*"))

        project = run("draft", EXAMPLE, "--stage", "route")
        if not (project / "SignalAdapter.kicad_pcb").is_file():
            raise RuntimeError("PCB missing")
        run("trace", project, "J1.2", "--expect", "DATA", "--with-pins", "J2.2", "R1.2")
        run("cost", project, "--prices", ROOT / "references" / "prices.csv", "--qty", "10")
        rules = json.loads(EXAMPLE.read_text(encoding="utf-8"))["rules"]
        rules["voltages"]["VCC"] = 5
        bad = folder / "wrong-voltage.json"
        bad.write_text(json.dumps(rules), encoding="utf-8")
        run("review", project, "--rules", bad, expected=4)
        output = run("fab", project)
        with zipfile.ZipFile(output / "SignalAdapter-bare-board.zip") as archive:
            if archive.testzip() or not any(n.endswith(".drl") for n in archive.namelist()):
                raise RuntimeError("Damaged archive or missing drill file")
        print("PASS: draft, trace, cost, voltage mismatch detection and fabrication ZIP")


if __name__ == "__main__":
    main()
