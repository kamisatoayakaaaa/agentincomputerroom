"""Real Docker HTTP/JDK/model smoke test; clean up only its unique test resources."""
import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "usb_dist"))
import docker_bootstrap as boot


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--skip-generation", action="store_true")
    parser.add_argument("--allow-emulation", action="store_true", help="Development smoke only; release testing uses native amd64")
    parser.add_argument("--port", type=int, default=18865)
    args = parser.parse_args()
    status = boot.probe_docker()
    if not status.ready:
        raise RuntimeError(status.error)
    if args.allow_emulation:
        status.architecture = "amd64"
    memory = boot.resources(status, "fallback")
    version = (ROOT / "usb_dist/VERSION").read_text(encoding="utf-8").strip()
    tag, _ = boot.image_identity(version)
    info = boot.inspect(status.cli, "image", tag)
    name = "agent-smoke-" + uuid.uuid4().hex[:10]
    temporary = tempfile.TemporaryDirectory(prefix="agent-container-test-")
    bundle = Path(temporary.name)
    shutil.copy2(ROOT / "usb_dist/config.json", bundle / "config.json")
    (bundle / "models").symlink_to(args.model_dir.resolve(), target_is_directory=True)
    options = argparse.Namespace(bundle=bundle, cache_dir=bundle/"cache", model="fallback", name=name,
                                 port=args.port, recreate=False, no_browser=True)
    try:
        boot.start_container(options, status, {"tag":tag, "content_sha256":boot.image_fingerprint(info)}, memory)
        container = boot.inspect(status.cli, "container", name)
        assert container["Config"]["User"] == "10001:10001"
        assert container["HostConfig"]["ReadonlyRootfs"]
        assert container["HostConfig"]["PortBindings"][str(args.port)+"/tcp"][0]["HostIp"] == "127.0.0.1"
        # Import the shipped native wheel, not a mock or the host's Python libs.
        boot.checked([status.cli,"exec",name,"python","-I","-S","-c",
                      "import sys;sys.path.insert(0,'/app/libs');import llama_cpp;print(llama_cpp.__version__)"])
        boot.checked([status.cli,"exec",name,"javac","-version"])
        url = "http://127.0.0.1:" + str(args.port)
        with urllib.request.urlopen(url) as response:
            html = response.read().decode()
        token = re.search(r'name="agent-token" content="([^"]+)"',html).group(1)
        def api(path, data=None):
            request = urllib.request.Request(url+path, data=json.dumps(data).encode() if data is not None else None,
                                            headers={"X-Agent-Token":token,"Content-Type":"application/json"})
            with urllib.request.urlopen(request,timeout=10) as response:
                return json.load(response)
        state = api("/api/state")
        assert state["jdk_available"] and state["version"] == version
        assert state["default_model"] == "fallback"
        assert not next(m for m in state["models"] if m["id"] == "primary")["available"]
        assert api("/api/conversations/"+"a"*24)["jobs"] == []
        if not args.skip_generation:
            assert next(m for m in state["models"] if m["id"] == "fallback")["available"]
            job = api("/api/chat", {"message":"法国首都是哪座城市？只回答中文城市名。", "model":"fallback"})
            deadline = time.monotonic()+900
            while time.monotonic() < deadline:
                detail = api("/api/jobs/"+job["id"])
                if detail["status"] not in ("queued","running"):
                    assert detail["status"] == "completed", detail
                    assert "巴黎" in detail["result"]["answer"]
                    print(json.dumps({"real_model_status":detail["status"],"result":detail["result"]},ensure_ascii=False),flush=True)
                    break
                time.sleep(2)
            else:
                raise TimeoutError("Real model smoke timed out")
        print("Container HTTP, native CPU library, JDK and loopback publishing: passed",flush=True)
    except BaseException:
        subprocess.run([status.cli,"exec",name,"python","-I","-S","-c",
                        "import urllib.request;print('Container-local HTTP:',urllib.request.urlopen('http://127.0.0.1:"+str(args.port)+"',timeout=5).status)"],timeout=15)
        raise
    finally:
        for command in (["container","rm","--force",name],["volume","rm",name+"-workspace"],["network","rm",name+"-local"]):
            subprocess.run([status.cli]+command,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=30)
        temporary.cleanup()


if __name__ == "__main__":
    main()
