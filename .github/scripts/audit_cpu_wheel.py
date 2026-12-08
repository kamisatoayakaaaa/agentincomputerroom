"""Build-only disassembly audit; LLVM and wheels never enter the portable app."""
import json
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
tool = shutil.which("llvm-objdump") or r"C:\Program Files\LLVM\bin\llvm-objdump.exe"
report = []
with tempfile.TemporaryDirectory() as temporary, zipfile.ZipFile(next((ROOT / "out").glob("*.whl"))) as wheel:
    for name in wheel.namelist():
        if not name.startswith("llama_cpp/lib/") or not name.endswith(".dll"):
            continue
        path = Path(temporary) / Path(name).name
        path.write_bytes(wheel.read(name))
        result = subprocess.run([tool, "-d", str(path)], capture_output=True, text=True, check=True)
        decoded = [line for line in result.stdout.splitlines() if "<unknown>" not in line and (
            re.search(r"^\s*[0-9a-f]+:\s+62\s", line) or re.search(r"\bzmm\d|%k[0-7]|\bk[0-7]\b", line))]
        report.append({"dll": path.name, "decoded_evex_or_avx512": len(decoded), "examples": decoded[:10]})
(ROOT / "out/instruction-audit.json").write_text(json.dumps(report, indent=2) + "\n")
print(json.dumps(report, indent=2))
if not report or any(item["decoded_evex_or_avx512"] for item in report):
    raise SystemExit("Native wheel contains decoded EVEX/AVX-512 instructions; review before release.")
