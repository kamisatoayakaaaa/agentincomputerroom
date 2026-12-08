"""Prepare a local Docker runtime and start the offline general chatbot.

This optional, online setup path is separate from run.bat. It never elevates,
enables Windows features, accepts a licence, or reboots on the user's behalf.
"""
import argparse
import ctypes
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import webbrowser
from dataclasses import asdict, dataclass
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
sys.path.insert(1, str(BASE.parent))  # source checkout; release ZIP has the downloader beside this file
from download_models import MODELS, download_verified, main as download_models, sha256_file

REPOSITORY = "kamisatoayakaaaa/agentincomputerroom"
INSTALLER = {
    "version": "4.99.0",
    "url": "https://desktop.docker.com/win/main/amd64/245822/Docker%20Desktop%20Installer.exe",
    "sha256": "a5e299131c9c53d60f3f752b162078945eb5faf6eedcf0be20a214c6e6cea444",
    "size": 623969712,
}
OWNER_LABEL = "io.agentincomputerroom.owner"
CONFIG_LABEL = "io.agentincomputerroom.config"
GIB = 1024 ** 3


class SetupError(RuntimeError):
    pass


def run(command, timeout=30):
    try:
        result = subprocess.run([str(x) for x in command], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                timeout=timeout, shell=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SetupError(str(exc)) from exc
    raw = result.stdout
    encoding = "utf-16-le" if b"\0" in raw[:100] else "utf-8"
    result.stdout = raw.decode(encoding, errors="replace").lstrip("\ufeff").strip()
    return result


def checked(command, timeout=30):
    result = run(command, timeout)
    if result.returncode:
        raise SetupError(result.stdout[-4000:] or "命令失败: " + str(command[0]))
    return result.stdout


def desktop_paths():
    roots = [Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/DockerDesktop",
             Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Docker/Docker"]
    return roots if os.name == "nt" else []


def find_cli():
    found = shutil.which("docker")
    if found:
        return found
    return next((str(root / "resources/bin/docker.exe") for root in desktop_paths()
                 if (root / "resources/bin/docker.exe").is_file()), None)


def find_desktop():
    return next((root / "Docker Desktop.exe" for root in desktop_paths()
                 if (root / "Docker Desktop.exe").is_file()), None)


@dataclass
class DockerStatus:
    cli: str = ""
    ready: bool = False
    system: str = ""
    architecture: str = ""
    memory: int = 0
    cpus: int = 0
    error: str = ""


def probe_docker(cli=None):
    cli = cli or find_cli()
    if not cli:
        return DockerStatus(error="未找到 Docker。")
    try:
        endpoint = os.environ.get("DOCKER_HOST") if not os.environ.get("DOCKER_CONTEXT") else None
        if not endpoint:
            endpoint = json.loads(checked([cli, "context", "inspect", "--format", "{{json .Endpoints.docker.Host}}"], 10))
        if not isinstance(endpoint, str) or not endpoint.startswith(("unix://", "npipe://")):
            return DockerStatus(cli=cli, error="当前 Docker 指向远程引擎；请选择本机 Docker Desktop/Linux context。")
        info = json.loads(checked([cli, "info", "--format", "{{json .}}"], 15))
        return DockerStatus(cli, True, info["OSType"], info["Architecture"], info["MemTotal"], info["NCPU"])
    except (SetupError, ValueError, KeyError, TypeError) as exc:
        return DockerStatus(cli=cli, error=str(exc))


def windows_requirements():
    if os.name != "nt" or platform.machine().lower() not in ("amd64", "x86_64"):
        raise SetupError("自动安装仅支持 Windows x64；其他系统请安装并启动本机 Docker。")
    if sys.getwindowsversion().build < 22631:
        raise SetupError("此安装路径要求 Windows 11 23H2（22631）或更新版本。")
    wsl = shutil.which("wsl.exe")
    if not wsl:
        raise SetupError("缺少 WSL 2。请由管理员按 Docker 官方说明启用；脚本不会自动提升权限或重启。")
    version = checked([wsl, "--version"], 15)
    match = re.search(r"(\d+)\.(\d+)\.(\d+)", version)
    if not match or tuple(map(int, match.groups())) < (2, 1, 5):
        raise SetupError("需要 WSL 2.1.5 或更新版本；请先由管理员更新 WSL。")
    if run([wsl, "--status"], 15).returncode:
        raise SetupError("WSL 尚未就绪；请检查 Windows 功能、内核安装和待完成的重启。")
    if not ctypes.windll.kernel32.IsProcessorFeaturePresent(21):
        raise SetupError("未检测到已启用的硬件虚拟化；请管理员检查 BIOS/UEFI 或虚拟机设置。")


def ensure_docker(args):
    status = probe_docker()
    if status.ready:
        return status
    if "远程引擎" in status.error:
        raise SetupError(status.error)
    desktop = find_desktop()
    if not desktop:
        if args.offline or args.no_install:
            raise SetupError(status.error + " 请先安装并启动 Docker，或使用 run.bat 直接运行。")
        windows_requirements()
        installer = args.cache_dir / ("Docker-Desktop-" + INSTALLER["version"] + ".exe")
        print("下载并校验官方 Docker Desktop；按用户安装，不启用系统功能。", flush=True)
        download_verified(INSTALLER["url"], installer, INSTALLER["sha256"], INSTALLER["size"])
        command = [str(installer), "install", "--user", "--backend=wsl-2"]
        if args.accept_docker_license:
            command.append("--accept-license")
        result = run(command, 1800)
        if result.returncode in (3010, 1641):
            raise SetupError("Docker 安装要求重启。请自行安排重启后，再运行本脚本。")
        if result.returncode:
            raise SetupError("Docker 安装失败：" + result.stdout[-3000:])
        desktop = find_desktop()
    if desktop:
        print("启动 Docker Desktop；首次启动可能需要在其窗口中接受使用协议。", flush=True)
        subprocess.Popen([str(desktop)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, shell=False)
    else:
        raise SetupError(status.error + " 请先启动 Docker 引擎。")
    deadline = time.monotonic() + args.wait_seconds
    while time.monotonic() < deadline:
        status = probe_docker()
        if status.ready:
            return status
        time.sleep(2)
    raise SetupError("Docker 未在等待时间内就绪。检查 Docker 窗口、WSL、协议或重启提示，再运行脚本。\n" + status.error)


def image_identity(version):
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:-[a-z0-9.]+)?", version):
        raise SetupError("VERSION 格式无效。")
    return "agentincomputerroom:" + version, "agentincomputerroom-" + version + "-linux-amd64.tar.gz"


def image_fingerprint(image):
    """Stable across Docker's classic and containerd stores (their .Id differs)."""
    config = image.get("Config") or {}
    root = image.get("RootFS") or {}
    normalized = {"os":image.get("Os"), "architecture":image.get("Architecture"),
                  "rootfs_type":root.get("Type"), "layers":root.get("Layers") or []}
    for key in ("User", "WorkingDir", "StopSignal"):
        normalized[key] = config.get(key) or ""
    for key in ("Env", "Entrypoint", "Cmd", "OnBuild", "Shell"):
        normalized[key] = config.get(key) or []
    for key in ("Labels", "ExposedPorts", "Volumes", "Healthcheck"):
        normalized[key] = config.get(key) or {}
    return hashlib.sha256(json.dumps(normalized, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def validate_manifest(data, version):
    tag, filename = image_identity(version)
    if not isinstance(data, dict) or data.get("version") != version or data.get("tag") != tag or data.get("platform") != "linux/amd64" or data.get("filename") != filename:
        raise SetupError("镜像清单的版本、名称或架构不匹配。")
    if any(not re.fullmatch(r"[0-9a-f]{64}", str(data.get(key, ""))) for key in ("sha256", "content_sha256")) or not re.fullmatch(r"sha256:[0-9a-f]{64}", str(data.get("image_id", ""))):
        raise SetupError("镜像清单缺少有效的 SHA-256。")
    if type(data.get("size")) is not int or not 0 < data["size"] < 2 * GIB:
        raise SetupError("镜像清单的文件大小无效。")
    return data


def load_manifest(args, version):
    folder = args.image_archive.parent if args.image_archive else args.cache_dir / version
    path = folder / "docker-image.json"
    if not path.is_file():
        if args.offline or args.image_archive:
            raise SetupError("缺少 docker-image.json；请与离线镜像文件一起复制。")
        url = "https://github.com/" + REPOSITORY + "/releases/download/v" + version + "/docker-image.json"
        print("下载镜像版本清单：v" + version, flush=True)
        with urllib.request.urlopen(url, timeout=30) as response:
            content = response.read(65537)
        if len(content) > 65536:
            raise SetupError("镜像清单过大。")
        data = validate_manifest(json.loads(content), version)
        folder.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return validate_manifest(json.loads(path.read_text(encoding="utf-8")), version)


def image_archive(args, manifest):
    path = args.image_archive or args.cache_dir / manifest["version"] / manifest["filename"]
    if args.offline or args.image_archive:
        if not path.is_file() or path.stat().st_size != manifest["size"] or sha256_file(path) != manifest["sha256"]:
            raise SetupError("离线镜像缺失或 SHA-256 不匹配。")
    else:
        url = "https://github.com/" + REPOSITORY + "/releases/download/v" + manifest["version"] + "/" + manifest["filename"]
        download_verified(url, path, manifest["sha256"], manifest["size"])
    return path


def inspect(cli, kind, name):
    result = run([cli, kind, "inspect", name], 30)
    if result.returncode:
        if re.search(r"no such|not found", result.stdout, re.I):
            return None
        raise SetupError(result.stdout or "无法读取 Docker 对象状态。")
    try:
        return json.loads(result.stdout)[0]
    except (ValueError, IndexError, TypeError) as exc:
        raise SetupError("Docker inspect 返回无效数据。") from exc


def ensure_image(args, status, manifest):
    current = inspect(status.cli, "image", manifest["tag"])
    if not current or image_fingerprint(current) != manifest["content_sha256"]:
        archive = image_archive(args, manifest)
        print("导入已校验的 Agent 镜像。", flush=True)
        checked([status.cli, "image", "load", "--input", str(archive)], 600)
        current = inspect(status.cli, "image", manifest["tag"])
    if not current or image_fingerprint(current) != manifest["content_sha256"] or current.get("Os") != "linux" or current.get("Architecture") != "amd64":
        raise SetupError("导入后的镜像内容或架构与发布清单不一致。")


def ensure_model(args):
    spec = MODELS[args.model]
    folder = args.bundle / "models"
    path = folder / spec["filename"]
    valid = path.is_file() and path.stat().st_size == spec["size"] and sha256_file(path) == spec["sha256"]
    if not valid:
        if args.offline:
            raise SetupError("离线模型缺失或校验失败：" + str(path))
        download_models(["--model", args.model, "--output", str(folder)])


def resources(status, model):
    if status.system != "linux" or status.architecture.lower() not in ("amd64", "x86_64"):
        raise SetupError("发布镜像需要本机 Linux amd64 引擎；Windows 请切换到 Linux containers。ARM 暂不作为此包的目标。")
    memory = min((6 if model == "primary" else 4) * GIB, int(status.memory * 0.9))
    if memory < (5 if model == "primary" else 3) * GIB:
        raise SetupError("Docker 虚拟机可用内存不足。请选择 2B 或在 Docker/WSL 设置中分配更多内存。")
    return memory


def deployment_owner(bundle):
    return hashlib.sha256(str(bundle.resolve()).encode("utf-8")).hexdigest()[:20]


def ensure_owned_resource(cli, kind, name, owner):
    existing = inspect(cli, kind, name)
    if existing:
        if (existing.get("Labels") or {}).get(OWNER_LABEL) != owner or (kind == "network" and existing.get("Internal")):
            raise SetupError("拒绝复用不属于此启动目录的 Docker " + kind + ": " + name)
        return
    command = [cli, kind, "create", "--label", OWNER_LABEL + "=" + owner]
    checked(command + [name])


def container_command(args, status, manifest, owner, fingerprint, config_path, memory):
    return [status.cli, "run", "--detach", "--name", args.name, "--pull=never", "--platform", "linux/amd64",
            "--label", OWNER_LABEL + "=" + owner, "--label", CONFIG_LABEL + "=" + fingerprint,
            "--init", "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges", "--pids-limit=256",
            "--memory", str(memory), "--cpus", str(max(1, min(4, status.cpus))),
            "--tmpfs", "/tmp:rw,nosuid,nodev,size=256m", "--network", args.name + "-local",
            "--publish", "127.0.0.1:{0}:{0}".format(args.port), "--env", "JAVA_AGENT_PORT=" + str(args.port),
            "--mount", "type=bind,source=" + str((args.bundle / "models" / MODELS[args.model]["filename"]).resolve()) +
                       ",target=/app/models/" + MODELS[args.model]["filename"] + ",readonly",
            "--mount", "type=bind,source=" + str(config_path.resolve()) + ",target=/app/config.json,readonly",
            "--mount", "type=volume,source=" + args.name + "-workspace,target=/app/workspace", manifest["tag"]]


def start_container(args, status, manifest, memory):
    owner = deployment_owner(args.bundle)
    config = json.loads((args.bundle / "config.json").read_text(encoding="utf-8-sig"))
    config.update(workspace_dir="workspace", model_path="models/" + MODELS["primary"]["filename"],
                  fallback_model_path="models/" + MODELS["fallback"]["filename"], default_model=args.model)
    config.setdefault("java", {}).update(javac_path="javac", java_path="java")
    identity = {"config": config, "port": args.port, "content_sha256": manifest["content_sha256"], "memory": memory}
    fingerprint = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    existing = inspect(status.cli, "container", args.name)
    if existing:
        labels = existing.get("Config", {}).get("Labels") or {}
        if labels.get(OWNER_LABEL) != owner:
            raise SetupError("同名容器不属于此启动目录；请改用 --name，脚本不会删除它。")
        if labels.get(CONFIG_LABEL) != fingerprint or args.recreate:
            if not args.recreate:
                raise SetupError("容器配置已变化。请加 --recreate 重建本项目容器；对话卷会保留。")
            checked([status.cli, "container", "rm", "--force", args.name])
            existing = None
        elif not existing.get("State", {}).get("Running"):
            checked([status.cli, "container", "start", args.name])
    if not existing:
        ensure_owned_resource(status.cli, "network", args.name + "-local", owner)
        ensure_owned_resource(status.cli, "volume", args.name + "-workspace", owner)
        config_path = args.cache_dir / "deployments" / owner / "config.json"
        config_path.parent.mkdir(parents=True, exist_ok=True)
        config_path.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if "," in str(config_path) or "," in str(args.bundle):
            raise SetupError("Docker 挂载目录暂不支持逗号，请将启动目录/缓存放在不含逗号的路径。")
        checked(container_command(args, status, manifest, owner, fingerprint, config_path, memory), 60)
    url = "http://127.0.0.1:" + str(args.port)
    deadline = time.monotonic() + 45
    last_error = ""
    while time.monotonic() < deadline:
        current = inspect(status.cli, "container", args.name)
        if not current or not current.get("State", {}).get("Running"):
            logs = run([status.cli, "logs", "--tail", "30", args.name]).stdout
            raise SetupError("容器未能保持运行：\n" + logs)
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                if response.status == 200 and response.headers.get("Server", "").startswith(("LocalChat/", "JavaChat/")):
                    print("Agent 已就绪：" + url, flush=True)
                    if not args.no_browser:
                        webbrowser.open(url)
                    return
                last_error = "HTTP {} / {}".format(response.status, response.headers.get("Server"))
        except OSError as exc:
            last_error = str(exc)
        time.sleep(1)
    logs = run([status.cli, "logs", "--tail", "30", args.name]).stdout
    raise SetupError("容器已启动，但网页尚未就绪：{}\n{}".format(last_error, logs))


def main(argv=None):
    for output in (sys.stdout, sys.stderr):
        if hasattr(output, "reconfigure"):
            output.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="检测/准备 Docker，导入 Agent 镜像并打开本机聊天页面")
    parser.add_argument("--bundle", type=Path, default=BASE)
    parser.add_argument("--cache-dir", type=Path, default=Path(os.environ.get("LOCALAPPDATA", str(Path.home() / ".cache"))) / "agentincomputerroom/docker")
    parser.add_argument("--check", action="store_true", help="只检测，不启动、安装或下载")
    parser.add_argument("--offline", action="store_true", help="禁止下载；Docker、镜像清单和模型须已准备好")
    parser.add_argument("--download-only", action="store_true", help="只下载镜像/模型，供离线复制，不安装或启动 Docker")
    parser.add_argument("--prepare-only", action="store_true", help="准备 Docker、镜像和模型，不启动 Agent")
    parser.add_argument("--no-install", action="store_true", help="Docker 缺失时不安装")
    parser.add_argument("--accept-docker-license", action="store_true", help="仅在你已阅读并接受 Docker 协议后使用；默认不自动接受")
    parser.add_argument("--image-archive", type=Path, help="离线 tar.gz；同目录须有 docker-image.json")
    parser.add_argument("--model", choices=list(MODELS), default="fallback")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--name", default="agentincomputerroom")
    parser.add_argument("--wait-seconds", type=int, default=180)
    parser.add_argument("--recreate", action="store_true", help="重建本启动目录拥有的容器，保留对话卷")
    parser.add_argument("--stop", action="store_true", help="停止本启动目录拥有的容器，保留数据")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)
    args.bundle, args.cache_dir = args.bundle.resolve(), args.cache_dir.resolve()
    if args.image_archive:
        args.image_archive = args.image_archive.resolve()
    if not 1 <= args.port <= 65535 or not 1 <= args.wait_seconds <= 1800 or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}", args.name):
        parser.error("端口、等待时长或容器名称无效。")
    try:
        if args.check:
            status = probe_docker()
            print(json.dumps(asdict(status), ensure_ascii=False, indent=2))
            if status.ready:
                resources(status, args.model)
                return 0
            return 2
        version = (args.bundle / "VERSION").read_text(encoding="utf-8").strip()
        image_identity(version)
        if args.stop:
            status = probe_docker()
            if not status.ready:
                raise SetupError(status.error)
            current = inspect(status.cli, "container", args.name)
            if not current or (current.get("Config", {}).get("Labels") or {}).get(OWNER_LABEL) != deployment_owner(args.bundle):
                raise SetupError("未找到本启动目录拥有的容器，不执行停止。")
            checked([status.cli, "container", "stop", args.name], 45)
            return 0
        if args.download_only:
            manifest = load_manifest(args, version)
            image_archive(args, manifest)
            ensure_model(args)
            print("离线材料已准备：复制 models，以及镜像文件和同目录 docker-image.json。")
            return 0
        status = ensure_docker(args)
        memory = resources(status, args.model)
        manifest = load_manifest(args, version)
        ensure_image(args, status, manifest)
        ensure_model(args)
        if not args.prepare_only:
            start_container(args, status, manifest, memory)
        return 0
    except (SetupError, OSError, ValueError, KeyError) as exc:
        print("Docker 准备未完成：" + str(exc), file=sys.stderr)
        print("可以继续使用 run.bat 的直接运行方式。", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
