# 机房 Agent · Agent in Computer Room

一个在本机运行的 **Java 编程聊天助手**。贴上题目或待补全代码，Agent 在对话中返回完整 Java 代码，自动编译检查，并根据错误最多修复 4 次。

默认交付一个简洁的浏览器 GUI：不需要管理文件夹，点击回复里的“复制代码”即可使用。支持继续发消息修改上一轮程序。

[English](README.en.md) · [Docker 自动准备](usb_dist/DOCKER.md) · [部署与验收](usb_dist/DEPLOYMENT.md) · [开发说明](docs/DEVELOPMENT.md) · [打包发布](docs/RELEASING.md)

![Java 聊天界面](docs/images/chat-home.jpg)

## 可以做什么

- **补全代码**：粘贴带 TODO / MISSING_PART 的 Java 类，返回完整代码。
- **生成程序**：根据题目生成 1–4 个关联 Java 文件，支持抽象类、接口和继承。
- **修复报错**：编译现有代码，将真实诊断回传给本地模型，再编译验证。
- **连续修改**：同一对话延续上一轮代码，不必重新粘贴；换题可新建对话。
- **直接取用结果**：流式显示生成过程，完整代码留在聊天中，一键复制。
- **本机运行**：模型、依赖、页面资源和对话记录均在本机，无在线 API、账号或 CDN。

初次生成之后最多进行 4 次修复。存在 main 入口时可执行 Java，并启用断言；没有入口时明确显示“仅编译通过”。编译通过不等于题目逻辑一定正确。

## Docker 快速开始

从 [Releases](https://github.com/kamisatoayakaaaa/agentincomputerroom/releases) 下载当前版本的 `docker-starter.zip`，解压后双击 **run_docker.bat**（宿主需已有 Python 3.9+）。
脚本先检测本机 Docker 引擎；Windows x64 缺少 Docker Desktop 时，在 WSL/虚拟化条件满足的情况下下载并校验官方安装器，按用户安装。
随后自动下载并导入 Agent 镜像、准备 1.5B 模型，打开同一个聊天界面。

镜像内包含 Python 3.11、JDK 17 和 Linux CPU 依赖。首次准备需要联网；可提前下载材料，使用 `--offline` 在机房导入。
首次启用 WSL 或受组织策略限制时仍需要管理员处理；脚本不自动提权、重启或接受 Docker 协议。
容器仅向本机发布网页端口，推理读取本地模型，不调用在线 API。完整选项见 [Docker 部署说明](usb_dist/DOCKER.md)。

## Windows 直接运行

完整便携包可同时携带 Python、JDK 和模型，准备完成后直接双击 `run.bat`，无需在机房安装 Java 或配置环境变量。Windows 默认自动选择目录中的 `runtime/jdk17/`；显式配置的 Java 路径仍优先。
已发布的 v0.5.0 旧 Windows ZIP 尚未包含此便携 JDK 支持；需要自带 Java 的完整包请按下方当前源码步骤准备。

从 Releases 下载 Windows x64 / Python 3.11 运行包，解压到可写目录。运行包不含模型，需要先在有网的准备机执行一次：

```console
runtime\python311\python.exe -I -S download_models.py --output models --model fallback
```

需要两款模型时把 `fallback` 换为 `all`。然后双击 **run.bat**，浏览器会打开：

```text
http://127.0.0.1:8765
```

直接输入题目或粘贴 Java 代码，选择模型后发送。Enter 发送，Shift + Enter 换行。首页提供三个带断言测试的练习，可以直接试用。

- 运行期间保留启动窗口；关闭窗口或 Ctrl+C 停止服务。
- `run.bat --port 8766` 可更换端口。
- `run_cli.bat` 保留终端模式。
- 已完成准备的整个运行目录可复制到离线 Windows 电脑。

## 从源码准备离线包

联网准备机需要 Python 3.9+ 与 pip，不要求管理员权限。在项目根目录执行：

```console
python bootstrap_python.py --portable
python bootstrap_jdk.py
python build_libs.py --python-version 3.11
python download_models.py --model all
python usb_dist/verify_bundle.py --models all
```

macOS/Linux 交叉准备 Windows 解释器时，第一条加 `--prepare-only`。Python 引导脚本可复用已有 3.11 x64；
`--portable` 会准备可随目录复制的官方 3.11.9 嵌入式包。这是固定的便携版本，不代表最新安全补丁。

只复制 **usb_dist/** 到机房。双击其中的 run.bat 即为正式 GUI 入口。
在当前平台试用时，依赖必须匹配当前平台；不能在 Mac 导入 Windows wheel，参见[开发说明](docs/DEVELOPMENT.md)。

## 目标环境

| 项目 | 要求 |
|---|---|
| 操作系统 | Windows 11 x64 |
| Python | CPython 3.11 x64；预装或准备好的便携解释器 |
| Java | 准备好的便携 JDK 17 自动选用，无需预装；也可在 config.json 指定已有 JDK |
| CPU | 支持 AVX2，纯 CPU 推理 |
| 内存 | 8 GB 优先 1.5B；16 GB 可选择 3B |
| C++ 运行库 | 适用的 x64 MSVCP140 / VCOMP140 等 DLL，详见部署说明 |
| 浏览器 | 预装的现代浏览器 |

直接运行包允许携带官方便携 Python 和校验清单内的官方 JDK 工具；libs 中不含额外 EXE。不引入 Ollama、llama-server、Node 或系统安装器。
Docker 是另外的可选运行路径，官方安装器下载到用户缓存，JDK 和 Linux 依赖放在镜像中。

## 模型和依赖

使用 Qwen 官方的 Qwen2.5-Coder-Instruct GGUF Q4_K_M：1.5B 约 1.12 GB、3B 约 2.10 GB。
下载固定仓库 revision，并核对长度、SHA-256 和 GGUF 标识。模型卡与许可证一并保留。

llama-cpp-python 延迟加载，默认 4 线程、4096 上下文、temperature=0.1。第三方包通过 pip --target 准备到 libs，
不使用 venv、不修改系统 PATH。Windows 依赖按目标版本打包，不混用 macOS/Linux 二进制。
GUI 后端使用 Python 标准库，前端为本地 HTML / CSS / JavaScript，无构建步骤。

## 测试与打包

```console
python -m unittest discover -s tests -v
python package_release.py --windows --full --docker-starter
```

测试不需要 GGUF 或 llama_cpp：使用模拟模型、临时 HTTP 服务及真实 JDK，覆盖三种模式、修复上限、聊天续写、停止任务、完整性校验和打包边界。
缺 JDK 的集成测试会明确跳过；完整检查应在有 JDK 的环境运行。

真实 1.5B 与 3B 已在 macOS CPU 开发机通过填空、OOP 生成和修复；3B 的 OOP 测试实际触发过编译报错自修复。
本地 GUI 也通过真实模型的补全与连续修改验证。这些结果不代替 Windows 机房的 DLL、AVX2、启动和性能验收。

打包生成源码 ZIP、无模型 Windows ZIP，以及包含两款模型的完整 U 盘 ZIP，并附 SHA-256。
GitHub 只提交源码；模型、原生库、解释器、聊天记录和开发日志均排除。详细说明见[打包发布](docs/RELEASING.md)。

## 本地数据与执行范围

HTTP 服务只监听 127.0.0.1，并检查 Host、Origin 和页面令牌，不对外提供公网服务。
对话和编译中间结果保存在本机 workspace，界面不要求用户操作这些文件。
Java 代码以当前用户权限运行；只处理可信题目与源码，进程超时管理不是操作系统沙箱。

项目源码尚未指定统一开源许可证。第三方组件及两款模型各自的许可证见[第三方记录](THIRD_PARTY_NOTICES.md)。
