# Docker 版：检测、准备与离线启动

Docker 模式把 Python 3.11、JDK 17 和 Linux CPU 推理依赖放在同一个镜像里，聊天界面保持不变。
当前发行镜像面向 **Linux amd64 引擎**，适用于 Windows x64 的 Docker Desktop / WSL 2，以及原生 Linux x64 Docker。
模型仍要求 AVX2 和足够内存。容器不能消除机房对安装器、虚拟化、联网或运行权限的限制。

## 一键准备

下载本版本的 `docker-starter.zip`，解压后双击 **run_docker.bat**。源码用户进入 `usb_dist` 运行同名脚本。
启动脚本需要已有 Python 3.9+；也可以放在本项目带便携 Python 的 Windows 运行包中执行。
容器里的 Python/JDK 与宿主机的版本无关。

默认流程：

1. 检查 Docker CLI、当前 context、本机引擎、Linux 模式、架构与虚拟机内存。
2. Docker Desktop 已安装但未启动时启动它。缺失时，检查 Windows / WSL 条件，再下载并校验官方安装器，以用户模式安装。
3. 从本仓库对应版本的 GitHub Release 下载镜像清单和压缩镜像，核对 SHA-256，导入后再核对镜像层和启动配置摘要。
4. 检查本地 2B 模型；缺失时下载固定版本的 Qwen3.5 GGUF（Unsloth 转换），校验大小与 SHA-256。
5. 启动容器并打开 `http://127.0.0.1:8765`。问题、文字和代码都在聊天界面内显示。

```console
run_docker.bat --check
run_docker.bat
run_docker.bat --model primary --port 8766 --recreate
```

`--check` 只检测，不安装、不启动、不下载。默认使用 2B；4B 请用 `--model primary --recreate`，需要更多虚拟机内存。
容器只挂载所选模型，界面的默认选择与内存配置保持一致；另一模型在容器中显示为未准备。切换时用上述命令重建容器，保留对话卷。直接运行的 `run.bat` 则可以在页面中切换完整包里的两款模型。
首次下载包括 Docker 安装器（若缺失）、Agent 镜像和约 1.28 GB 的 2B 模型，请在联网准备阶段执行。
默认缓存目录为 `%LOCALAPPDATA%\agentincomputerroom\docker`，不会把安装器塞进 libs 或修改 Python 的系统 PATH。

## Windows 自动安装的边界

- 固定下载官方 Docker Desktop **4.99.0 / build 245822** Windows x64 安装器；使用版本目录中的官方 SHA-256 校验。
- 自动安装路径要求 Windows 11 23H2 / build 22631 或更新、WSL 2.1.5+ 且状态正常、已开启硬件虚拟化。
- 使用官方 `install --user --backend=wsl-2`，不请求提权、不自动启用 Windows 功能、不自动重启。
- 首次启用 WSL、BIOS 虚拟化、组织策略或待重启条件可能需要管理员处理。脚本报告原因后退出，可继续用 `run.bat` 直接运行。
- 默认不代替使用者接受 Docker 协议；首次启动在官方窗口确认。已经阅读并同意协议的使用者，可显式传入 `--accept-docker-license`。
- Docker CLI 已存在不等于引擎可用；脚本会实际查询引擎。远程 Docker context 不作为机房本地运行环境。

官方依据：[安装与用户模式](https://docs.docker.com/desktop/setup/install/windows-install/)、[Windows 权限说明](https://docs.docker.com/desktop/setup/install/windows-permission-requirements/)、[固定安装包校验值](https://desktop.docker.com/win/main/amd64/245822/checksums.txt)。

## 完全离线的机房

离线机房需提前拥有可用 Docker / WSL。可在联网准备机只下载材料，不启动或安装 Docker：

```console
run_docker.bat --download-only --cache-dir docker-cache
```

将启动目录中的代码、`models`，以及 `docker-cache` 一起复制到目标机。镜像和清单同目录保存，不能只复制 tar.gz。
以 0.6.0 为例，在启动目录运行：

```console
run_docker.bat --offline --image-archive docker-cache\0.6.0\agentincomputerroom-0.6.0-linux-amd64.tar.gz
```

`--offline` 不发起下载；缺模型、清单或可用 Docker 时会明确报错，不暗中联网。
也可以先 `--prepare-only` 完成 Docker、镜像和模型准备，再在同一台机器用 `--offline` 启动。
已导入且内容摘要匹配的镜像不会重复导入；下载支持断点续传，文件校验失败不会作为有效镜像使用。

## 停止、升级与数据

```console
run_docker.bat --stop
run_docker.bat --recreate
run_docker.bat --name agent-classroom2 --port 8766
```

正常重复启动会复用本启动目录拥有的容器。改变版本、端口或配置后，用 `--recreate` 重建，保留对话卷。
脚本不会删除其他项目的同名容器、网络或卷；换了启动目录而遇到归属冲突时，使用不同的 `--name`。
关闭启动窗口不会停止已在后台运行的容器，用 `--stop` 停止。

模型只读挂载；聊天记录位于 `<容器名>-workspace` Docker 卷。镜像、源码包均不包含你的对话。
应用使用非 root 用户、只读根文件系统、独立 bridge 网络，并只在宿主 `127.0.0.1` 发布网页端口。
推理读取本地 GGUF，不调用在线 API；网络配置不等于出站防火墙。需要禁止所有出站流量时使用机房网络策略。
不挂载 Docker socket 或用户主目录。不要自行把端口改为全网发布。

## 自行构建与验证

在源码仓库根目录，使用可用的 Docker Engine：

```console
docker build --platform linux/amd64 -t agentincomputerroom:0.6.0 .
python download_models.py --model fallback
python docker/smoke_test.py --model-dir usb_dist/models
python docker/export_image.py --output dist/docker-local
```

`smoke_test.py` 会创建独立的测试容器/卷/网络，验证网页、真实 Linux 原生依赖、JDK、本机端口发布和真实通用模型回答，再清理自己创建的资源。
ARM 开发机可用 `--allow-emulation --skip-generation` 仅做模拟架构的基本检查；这不代替 amd64 原生模型验收。
Windows 安装流程以模拟测试覆盖，不代表已经在任意机房执行安装；仍需目标机器实际检查。

本机开发镜像可导出后用 `--image-archive` 指向其 tar.gz 和同目录清单启动。不要将 Windows libs 复制进 Linux 镜像。
