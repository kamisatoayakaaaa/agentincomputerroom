# Windows 便携准备与验收

目标为 Windows 11 x64、CPython 3.11、AVX2/FMA/F16C CPU，面向八代酷睿 i5、8–16 GB 内存。运行时完全离线，通用聊天不需要系统 Python、Java 或 Docker。完整目录包含用户授权的便携 Python 与 JDK；`libs/` 中不携带额外 EXE，也不携带安装器。

## 已有完整包

把整个目录复制到桌面，等待完成后双击 `run.bat`。目录名可以有中文和空格；所有配置路径都相对于程序目录。不要保留指向 U 盘或准备机的 `runtime/python311.path`。完整包优先使用 `runtime/python311/python.exe`。

双击 `check_env.bat` 做基础检查；双击 `validate.bat` 做文件及实际模型检查。后者会创建新的 `acceptance-reports/时间/`，记录原始回答及判定。发布时的 Windows CI 证据保存在 `validation/`，它不是这台物理电脑的实机结果。

## 从源码准备完整目录

以下命令只在有网的准备机运行，需已有 Python 与 pip。目标电脑不运行 pip。

```console
python bootstrap_python.py --portable --prepare-only
python bootstrap_jdk.py
python bootstrap_msvc.py --output .build/msvc-x64 --python-bundle usb_dist
python build_libs.py --python-version 3.11 --runtime-dll-dir .build/msvc-x64
python download_models.py --model all
```

- Python：从 python.org 下载固定的 3.11.9 Windows x64 嵌入式 ZIP，核对 SHA-256，配置私有 `._pth`，保留许可证。没有管理员权限、PATH 或注册表修改。3.11.9 是这里固定的便携版本，不宣称是最新 Python 安全版本。
- JDK：从 Eclipse Temurin 官方下载固定 17.0.21.1+2 Windows x64 ZIP，校验后放在 `runtime/jdk17/`，保留完整 legal、NOTICE 和源码 ZIP。它仅服务可选编译功能。
- Microsoft C++ DLL：从固定且校验过的官方发行文件提取 x64 DLL，不执行安装器，也不把安装器放进运行包。在 Windows 使用系统 `expand.exe`；跨平台准备可以传 `--extracted-dir 已解包目录 --license-file 许可文件`，仍检查固定 DLL 哈希。DLL 同时补入私有 Python 和 `libs/native/`。
- 推理库：默认下载本项目 Release 的固定 AVX2 兼容 wheel。原始构建见 `.github/workflows/cpu-compat.yml`，不会在机房临时编译 C++。
- 模型：4B 来自 ggml-org，2B 来自 Unsloth，基础模型及许可来自 Qwen 官方；转换仓库和基础仓库分别固定 commit，校验 GGUF 大小与 LFS SHA-256。`.part` 续传成功并通过校验后才成为最终模型文件。

已有匹配 wheel 时可明确指定它的哈希：

```console
python build_libs.py --python-version 3.11 --llama-wheel path/to/llama_cpp_python.whl --llama-sha256 EXPECTED_SHA256 --runtime-dll-dir .build/msvc-x64
python build_libs.py --python-version 3.11 --offline --wheelhouse .build/cp311-win_amd64/wheels --runtime-dll-dir .build/msvc-x64
```

第一行的 wheel 必须保留原文件名，`EXPECTED_SHA256` 替换为经过验证的实际摘要。下载和安装均在临时目录进行，验证失败保留原 libs。检查 wheel 标签、Requires-Python、RECORD、依赖约束、PE 架构以及文件清单；移除不必要的命令入口和 EXE，保留必要 DLL 及许可。换 Python 主次版本应重新指定 `--python-version`，不能混用 cp311 与 cp312 的 PYD；当前发布验收只覆盖 3.11 x64。

**维护者发行包使用 `assemble_portable.py` 从成功的 Windows CI 组件组装**，同时核对测试时的应用文件哈希，避免把未测试的库混入包。具体见仓库 `docs/RELEASING.md`。

## 复制前与复制后检查

在准备机可执行静态检查，不导入 Windows DLL：

```console
python usb_dist/verify_bundle.py --models all --report reports/integrity.json
```

在复制后的 Windows 目录执行：

```console
runtime\python311\python.exe -B -X utf8 -I -S check_env.py
runtime\python311\python.exe -B -X utf8 -I -S verify_bundle.py --check-runtime --models all --report acceptance-reports/integrity.json
runtime\python311\python.exe -B -X utf8 -I -S acceptance.py --model all --timeout 900
run.bat
```

如果只下载了一款，使用 `--model primary` 或 `--model fallback`，并把完整性检查的 `--models all` 改成同一选择。JDK 版本可用 `check_env.py --java` 单独检查；聊天不依赖这一项。

需要分别确认：

| 项目 | 判定 |
|---|---|
| 文件完整性 | 库、解释器、JDK、所选模型的清单与哈希一致 |
| CPU 与原生加载 | AVX2 检查、DLL/PYD 导入、真实模型生成成功 |
| 回答质量 | 查看每项 `cases[].ok` 和 `quality_ok`，失败不能当作正确答案 |
| 可复制性 | 换盘符、中文带空格目录、移除系统 Python/Java 路径后仍能启动 |
| 网页 | 输入中文、模型切换、连续追问、复制文字及代码、停止、刷新历史 |
| U 盘同步 | 目标位置文件存在，哈希与已验收的源目录一致，等待写入结束再拔盘 |

`ok` / `windows_accepted` 记录部署与运行状态；`quality_ok` 单独记录样例质量。模型在子进程中运行，崩溃、超时或无输出不会算运行成功。完整样例和参考解答见仓库 `docs/MODELS.md`。默认模型 4B 通过内容抽查后才生成发行验收报告；2B 的已知错误会保留。

## 故障定位

- **0xC000001D / -1073741795**：CPU 非法指令。不要把它简单归因为缺 Python；检查随包兼容 wheel 和 CPU。仅看到 DLL 内有高阶指令也不足以证明不兼容，编译器可能带运行时分派；应结合构建选项、指令审计及真实执行验证。
- **WinError 126 / 缺 DLL**：检查 `libs/native` 和私有 Python 中的 MSVC DLL，以及文件完整性。
- **PYD/Python 版本不匹配**：使用随包 Python 3.11 x64，不混入本机或其他系统的 libs。
- **内存不足、回复太慢**：切换 2B、关闭其他程序；必要时降低 `n_ctx` 或 `max_tokens`，修改后重新启动并验收。
- **上下文不足**：缩短本轮输入或开始新对话，不能靠无限增大上下文解决 8 GB 内存限制。
- **页面打不开**：先检查启动窗口，必要时用 `run.bat --port 8766`。确认服务仍在运行。
- **系统策略阻止解释器/DLL**：记录被拦截组件并由机房确认允许的运行方式；程序不规避执行策略。

机房部署不需要 Docker；可选 Docker 的安装、WSL 与权限条件见 `DOCKER.md`。不具备 Docker 权限时继续使用便携 Python 入口。
