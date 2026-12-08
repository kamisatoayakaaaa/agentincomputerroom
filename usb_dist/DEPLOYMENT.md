# Windows 11 x64 准备与机房验收

本文说明 `run.bat` 的直接运行方式。可选 Docker 自动检测、安装与镜像导入见 [DOCKER.md](DOCKER.md)。
Docker 路径的权限与 WSL 前置条件单独检查；直接运行方式不需要 Docker。

目标为 CPython 3.11 x64、JDK 17、AVX2 CPU。所有联网操作在准备阶段完成，
机房只复制 `usb_dist/` 并离线运行，默认 GUI 为本地浏览器聊天界面。用户已明确授权便携 Python 和 JDK：
允许携带 `runtime/python311/python.exe` 及 `runtime/jdk17/` 清单内的官方 JDK 工具，`libs/` 不包含额外 EXE。

## 一、联网准备机

在项目根目录执行。以下 `python` 是准备机已有的 Python 3.9+（macOS 可改为 `python3`），
打包脚本还要求该解释器有 pip。它不要求准备机与目标机使用同一种操作系统或 Python 主次版本。

```console
python bootstrap_python.py
python bootstrap_jdk.py
python build_libs.py --python-version 3.11
python download_models.py --model all
```

`bootstrap_python.py` 在 Windows 上先检查已有 3.11 x64，找到则保存解释器路径；找不到时下载
[Python.org 官方 Windows 嵌入式包](https://www.python.org/downloads/release/python-3119/)，
校验固定 SHA-256 后解包至 `usb_dist/runtime/python311/`。不运行安装器、不申请管理员权限、
不写注册表、不修改系统 PATH。删除不需要的 `pythonw.exe`，保留许可证；私有 `._pth` 配置只启用
解释器标准库、本地 libs 和应用目录，不启用系统 site-packages。

需要保证可整目录复制时，使用 `python bootstrap_python.py --portable`；在 macOS/Linux 交叉准备时
使用 `python bootstrap_python.py --portable --prepare-only`，后者不执行 Windows 二进制。
已有官方 ZIP 可通过 `--archive 路径` 离线配置，仍必须通过同一 SHA-256 校验。
此脚本需要某个已有 Python 来执行；若准备机连任何 Python 都没有，需要先由准备人员取得解释器。

便携包固定为 **3.11.9**，这是 Python 3.11 最后一个提供常规 Windows 二进制的 bugfix 版本；
后续 3.11 安全维护版本可能更新。已有更高补丁版本的 3.11 x64 可直接复用，依赖 ABI 同属 cp311。
不要把“3.11.9 便携包可用”误写为“已安装最新 Python 安全补丁”。
参见 [Python 嵌入式发行说明](https://docs.python.org/3.11/using/windows.html#the-embeddable-package)。

## 二、依赖打包与重建

便携 JDK 使用官方 [Eclipse Temurin Windows x64 ZIP](https://github.com/adoptium/temurin17-binaries/releases/tag/jdk-17.0.21.1%2B2)，固定版本 **17.0.21.1+2**。`bootstrap_jdk.py` 核对官方 SHA-256、检查 ZIP 路径及原生架构，再完整解包到 `runtime/jdk17/`，保留模块和许可证，不运行安装器。
已有 ZIP 时可用 `python bootstrap_jdk.py --archive 文件.zip` 离线准备。运行器在 Windows 默认使用该目录的编译器和 JVM，不设置系统 PATH、JAVA_HOME 或注册表；显式配置的 Java 路径优先，没有随包 JDK 时才保留原有系统 Java 用法。Linux Docker 继续使用镜像内的 Linux JDK。

`build_libs.py` 从 [llama-cpp-python 官方 CPU wheel 索引](https://abetlen.github.io/llama-cpp-python/whl/cpu/llama-cpp-python/)
选择固定版本（默认 0.3.38）的兼容 wheel，再从 PyPI 下载依赖。只接受二进制 wheel，缺少目标 wheel
时明确失败，不会临时编译 C/C++ 或下载构建工具。

```console
python build_libs.py --python-version 3.11
python build_libs.py --python-version 3.11 --offline
python build_libs.py --python-version 3.12 --output usb_dist_py312/libs
```

缓存按目标分开放在 `.build/cp311-win_amd64/wheels/`，不放入 U 盘运行目录。
`requirements.lock` 记录每个 wheel 的固定版本和 SHA-256；`source.json` 记录 CPU wheel 来源。
`--offline --wheelhouse 路径` 可用已有 wheel 集合重建。请保留这两份记录及原 wheels；
换 Python 主次版本必须重新打包，不能复用 cp311 的 numpy/MarkupSafe 二进制扩展。
其他目标版本应使用对应解释器直接运行入口；便携引导脚本专用于 3.11。

构建时逐项检查：

1. wheel 文件名标签、Requires-Python、METADATA 身份和每项 RECORD 哈希。
2. 按目标 Windows 环境计算依赖 marker，确认包版本约束形成完整依赖集合。
3. `pip install --target` 安装到临时目录；删除 EXE、命令入口等不需要的文件。
4. 保留 `bin/` 内真正的 DLL，检测 PE 为 AMD64 DLL，并计算依赖图。
5. 生成 `libs/manifest.json`，记录文件大小、SHA-256、包版本、移除项和外部 DLL；
   校验全部通过后替换旧 libs，失败保留旧目录。

`libs/bin/llama-common.dll` 是上游 wheel 附带的命令行辅助库，Python 包不加载它。
清单保留此文件，但原生依赖追踪从 Python 扩展和包内 DLL 出发，未引用的辅助库不会造成
本应用对 OpenSSL 等无关组件的假需求。

微软 C++ 运行库是单独的机器条件。当前 wheel 的运行依赖中包括 `MSVCP140.dll`、`VCOMP140.DLL`、
`VCRUNTIME140.dll` 和 `VCRUNTIME140_1.dll`；便携 Python 包含其中的 VCRUNTIME 文件，但不保证另外两项存在。
机房已有相应 x64 运行库即可；若没有，可在有权分发的前提下从已准备好的官方运行库目录补充 DLL：

```console
python build_libs.py --python-version 3.11 --offline --runtime-dll-dir C:/prepared/msvc-x64
```

该参数只复制该目录的 AMD64 DLL 到 `libs/native/` 并纳入清单，不下载或运行 VC 安装器。
DLL 来源和版本须可靠；具体部署方式参见 [Microsoft 的应用本地运行库部署说明](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files)。
未在目标机加载成功之前，静态依赖清单通过不等于原生运行环境通过。

## 三、模型文件

下载器固定到 Qwen 官方仓库的 commit，支持 `.part` 续传；校验完整长度和官方 LFS SHA-256 后
才将文件改成最终 `.gguf` 名称。每款模型同时携带官方许可证和模型说明；失败的 `.part` 不会被推理器加载。

| 选择 | 文件 | 字节数 | 固定 SHA-256 |
|---|---|---:|---|
| fallback | qwen2.5-coder-1.5b-instruct-q4_k_m.gguf | 1,117,320,768 | `cc324af070c2ecbfd324a30884d2f951a7ff756aba85cb811a6ec436933bb046` |
| primary | qwen2.5-coder-3b-instruct-q4_k_m.gguf | 2,104,932,800 | `724fb256bec1ff062b2f65e4569e871ad2e95ab2a3989723d1769c54294730b7` |

来源：[1.5B 官方仓库](https://huggingface.co/Qwen/Qwen2.5-Coder-1.5B-Instruct-GGUF)、
[3B 官方仓库](https://huggingface.co/Qwen/Qwen2.5-Coder-3B-Instruct-GGUF)。
`models/manifest.json` 记录 commit、来源、模型与文档校验值。可只下载 `--model fallback` 或 `--model primary`。
若完整 `.part` 的哈希失败，需先移走该损坏 `.part` 再重下；不会自动把损坏文件当成功文件。

## 四、复制前静态校验

在项目根目录执行（不需要加载 Windows DLL）：

```console
python usb_dist/verify_bundle.py --models all --report reports/bundle-integrity.json
```

要求 `ok=true`，库文件无丢失/变更/额外文件，模型哈希一致，便携 Python 校验一致，
EXE 列表只允许用户授权的 `runtime/python311/python.exe` 和 JDK 清单内的官方工具；额外或校验不符的 EXE 会报错。
开发机如果不是目标 Windows，不要对最终 Windows libs 添加 `--check-runtime` 并期待通过。

仅将 **usb_dist 整个目录** 复制到机房本地可写目录，保留 models、libs、runtime 的相对位置；
不要把 `.build/`、wheel 缓存或本机 macOS 测试依赖混进去。

## 五、目标 Windows 机验收

下面命令在复制后的 `usb_dist/` 中执行，便携 Python 已准备。使用预装 3.11 时可将
`runtime\python311\python.exe` 替换为该解释器的绝对路径。

```console
runtime\python311\python.exe -I -S check_env.py
runtime\python311\python.exe -I -S verify_bundle.py --check-runtime --models all --report acceptance-reports/integrity.json
runtime\python311\python.exe -I -S acceptance.py --model all --timeout 900
run.bat
```

验收记录必须分别确认：

| 项目 | 通过标准 |
|---|---|
| 解释器与 JDK | CPython 3.11 x64 能启动，javac/java 能返回版本并编译执行 Java |
| 文件完整性 | 所有清单通过，模型和 Python 哈希一致，libs 无额外 EXE |
| 原生条件 | AVX2 可用，所需 Microsoft C++ DLL 能加载，llama_cpp 能导入 |
| 1.5B / 3B | 所选模型实际加载，完成填空、OOP 生成、编译报错修复三个用例 |
| 人工测试 | 每个用例必须编译通过、运行成功并输出固定的 BANK OK / OOP OK / REPAIR OK |
| 启动入口 | run.bat 打开本机聊天页；能选择模型、粘贴代码、复制回复、继续修改和停止任务；中文路径可用 |

`acceptance.py` 将模型分别放入子 Python 进程，原生崩溃、超时或失败不会被写成通过；
默认每个模型总超时 900 秒，可按机器速度调整。每轮源码、模型原始输出、编译诊断和 Java 结果
保存在 `acceptance-reports/时间/`，最终看 `acceptance.json` 的 `ok`、`windows_accepted` 和各用例字段。
8 GB/较慢机器可先用 `--model fallback`；该结果只覆盖 1.5B，不代表 3B 已验收。

GUI 只监听 `127.0.0.1:8765`，前端不使用 CDN。浏览器打开后直接输入题目或粘贴代码，无需选择文件夹。
`run_cli.bat` 保留原终端菜单；端口被占用时可使用 `run.bat --port 8766`。

未加载模型的 `check_env.py`、只编译成功或无断言的 main 正常退出，都不能单独作为最终验收。
测试源码由程序保留原件，不允许模型改写断言。若任务需要更多正确性保证，请另加题目对应的测试。

## 六、常见失败的处理

- **Python 不能启动**：重新运行引导脚本或明确指定可用的预装解释器；若目标机阻止便携解释器，记录失败，不规避执行策略。
- **版本/位数不匹配**：按实际 Python 主次版本重建 libs；x86/ARM64 不能使用本 x64 包。
- **缺少 MSVCP140/VCOMP140**：准备对应 x64 运行库 DLL，或让机房提供已安装的运行环境，然后重新验收。
- **非法指令/原生崩溃**：检查 CPU AVX2 和 wheel 架构；保留子进程日志，不把它当作 Java 源码错误重试。
- **内存不足/超时**：切换 1.5B、关闭其他程序，或降低 n_ctx；调整后重新运行所选模型验收，不沿用旧记录。
- **生成失败**：查看最后一轮诊断与 response.txt；最多 4 次修复用尽后失败，未通过源码不会出现在成功 output 目录。

开发机可使用 `acceptance.py --development --bundle 路径` 测试本机适配的独立依赖目录。
此模式即使全部通过，`windows_accepted` 仍为 false；Mac 上的结果不能代替机房实机验收。
