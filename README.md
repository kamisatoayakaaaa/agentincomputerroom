# 机房 Agent · Agent in Computer Room

一个可以放进 U 盘、复制到 Windows 桌面运行的**通用离线文字聊天助手**。界面类似简洁的 Codex 对话：输入问题，阅读流式回答，复制文字或代码，继续追问。

支持知识学习、写作、翻译、计算和多语言编程。默认聊天不执行代码，也不要求安装 Java、Docker 或登录账号。

[English](README.en.md) · [下载发行包](https://github.com/kamisatoayakaaaa/agentincomputerroom/releases) · [机房部署](usb_dist/DEPLOYMENT.md) · [模型与实测说明](docs/MODELS.md)

## 直接使用

### 已有完整 U 盘目录

1. 把整个 `agentincomputerroom-0.6.0` 文件夹复制到桌面或其他可写目录。
2. 复制完成后可以拔出 U 盘。打开桌面上的文件夹，双击 `run.bat`。
3. 浏览器自动打开 `http://127.0.0.1:8765`。选择模型，直接发送消息。
4. 用完关闭启动窗口或按 `Ctrl+C`。只关浏览器标签页不会停止后台服务。

完整目录包含 Python 3.11 x64、CPU 推理依赖、两款 GGUF 和可选便携 JDK，无需在目标机安装组件。不要只复制 `run.bat`，也不要把目录里的 `libs`、`models` 或 `runtime` 单独移走。路径按启动文件位置解析，不依赖盘符、用户名或工作目录。

### 从 GitHub 下载

下载 Release 的 `windows-x64-py311.zip` 并解压。这个发行包包含运行环境，但**不包含模型权重**。在有网的准备机上双击 `prepare_models.bat` 下载默认 4B；也可以运行 `prepare_models.bat fallback` 只下载 2B，或 `prepare_models.bat all` 下载两款。校验完成后把整个目录带到离线电脑，双击 `run.bat`。

GitHub 的 “Code → Download ZIP” 是开发源码，不是即用运行包。

## 运行条件与模型

Windows 11 x64、支持 AVX2/FMA/F16C 的 Intel/AMD CPU，面向八代酷睿 i5 等 CPU-only 电脑。16 GB 内存优先；8 GB 可以选择轻量模型并关闭其他占内存的程序。运行中不联网，不修改系统 PATH 或注册表，不申请管理员权限。

| 模型 | 文件大小 | 用法 |
|---|---:|---|
| Qwen3.5-4B Q4_K_M | 3.03 GB | 完整包默认；较大的通用模型，16 GB 内存优先 |
| Qwen3.5-2B Q4_K_M | 1.28 GB | 8 GB 或速度优先；回答质量与指令遵循能力较弱 |

两款都是通用模型，不是 Coder 专用版。这里使用其文字能力，不包含图片上传、语音或联网搜索。小模型会出错；2B 已在开发机的一次 `17 × 23` 测试中答错，因此不能把“本地运行成功”等同于“回答正确”。完整原始测试与参考答案随验收记录保留。

`config.json` 默认 4096 tokens 上下文、4 个推理线程、2048 tokens 最大输出，关闭思考模式，temperature 0.3。上下文不足时按完整轮次省略早期对话并提示，不截断当前问题；长问题可能被明确拒绝。达到输出上限会标记为未完。历史保存在本机 `workspace/chat/`。

## 其他入口

- `run_cli.bat`：通用终端聊天；`/new` 新话题，`/model primary` 或 `/model fallback` 切模型，`/exit` 退出。
- `run.bat --port 8766`：默认端口被占用时更换端口。
- `check_env.bat`：快速检查解释器与原生库，不加载模型。
- `validate.bat`：文件校验和两款模型的实际运行检查，需要几分钟。
- `run_docker.bat`：可选容器入口，见 [Docker 说明](usb_dist/DOCKER.md)。直接运行不依赖 Docker；Docker 无法替代 CPU 指令兼容性或学校权限要求。

旧 Java 编译闭环保留为可选开发工具：使用随包 Python 执行 `src/main.py --help`。它不会参与普通聊天；原有最多 4 次自动修复、只读测试与 UTF-8 编译约束继续适用。

## 开发与打包

只使用 Python 标准库实现 HTTP、任务管理和界面后端；前端是本地 HTML/CSS/JS，无 Node 构建、CDN 或 Agent 框架。推理通过 `libs/` 中的 `llama-cpp-python` DLL，在独立进程中运行；停止或超时会回收任务进程。

```console
python -B -m unittest discover -s tests -v
python bootstrap_python.py --portable --prepare-only
python bootstrap_jdk.py
python bootstrap_msvc.py --output .build/msvc-x64 --python-bundle usb_dist
python build_libs.py --python-version 3.11 --runtime-dll-dir .build/msvc-x64
python download_models.py --model all
```

以上准备阶段需要网络。`bootstrap_msvc.py` 的官方 CAB 解包步骤使用 Windows 自带 `expand.exe`；跨平台准备可提供已校验 DLL 目录，见[部署说明](usb_dist/DEPLOYMENT.md)。目标机不运行安装器、不在线安装依赖。Python 与 JDK 是用户授权随包提供的官方运行时；`libs/` 不允许任何额外 EXE。

Windows 默认 wheel 来自本项目经过验证的 AVX2 构建，不再直接使用可能针对新 CPU 优化的上游 Windows wheel。版本、SHA-256、构建证据、模型来源和文件完整性记录均随包保存。更换 Python 主次版本需要重新打包匹配的依赖；本项目实际验收目标是 CPython 3.11 x64。

[发行维护流程](docs/RELEASING.md) · [第三方许可](THIRD_PARTY_NOTICES.md)
