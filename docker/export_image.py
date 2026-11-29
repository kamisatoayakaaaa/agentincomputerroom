"""Export one tested Linux amd64 image and its checksummed release manifest."""
import argparse
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "usb_dist"))
from docker_bootstrap import image_fingerprint


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    version = (ROOT / "usb_dist/VERSION").read_text(encoding="utf-8").strip()
    tag = "agentincomputerroom:" + version
    info = json.loads(subprocess.check_output(["docker", "image", "inspect", tag]))[0]
    if info["Os"] != "linux" or info["Architecture"] != "amd64":
        raise SystemExit("Only the tested Linux amd64 image can be exported.")
    args.output.mkdir(parents=True, exist_ok=True)
    destination = args.output / ("agentincomputerroom-" + version + "-linux-amd64.tar.gz")
    temporary = destination.with_suffix(".gz.part")
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(["docker", "image", "save", tag], stdout=subprocess.PIPE, stderr=errors)
        try:
            with gzip.open(temporary, "wb", compresslevel=6) as archive:
                shutil.copyfileobj(process.stdout, archive, length=1024 * 1024)
            process.stdout.close()
            code = process.wait(timeout=60)
            if code:
                errors.seek(0)
                raise RuntimeError(errors.read(4000).decode("utf-8", "replace"))
            os.replace(temporary, destination)
        except BaseException:
            process.kill()
            process.wait()
            temporary.unlink(missing_ok=True)
            raise
    digest = hashlib.sha256()
    with destination.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    manifest = {"version":version, "tag":tag, "platform":"linux/amd64", "image_id":info["Id"],
                "content_sha256":image_fingerprint(info),
                "filename":destination.name, "size":destination.stat().st_size, "sha256":digest.hexdigest()}
    (args.output / "docker-image.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
