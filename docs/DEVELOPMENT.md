# 开发、测试与本机试用

## 结构

```text
usb_dist/
  run.bat                 默认 GUI 入口
  run_cli.bat             备用 CLI
  launch.py               选择匹配的本地 Python
  web_server.py           仅本机 HTTP、对话历史、串行任务管理
  web_worker.py           独立进程内的模型与编译闭环
  web/                    无构建步骤的 HTML / CSS / JavaScript
  src/main.py             确定性状态机和 CLI
  src/llm_engine.py       延迟加载本地 GGUF，明确禁止 GPU 卸载
  src/prompts.py          文本提示，不使用 JSON Function Calling
  src/extractor.py        提取并验证 Java 文件名
  src/java_runner.py      javac / java、诊断、超时、断言
```

聊天请求自动识别粘贴的 Java 类。后续消息带入最近一轮代码与上一轮要求，不累积整个聊天日志。
生成结果直接显示为聊天代码块；内部临时文件用于 javac 和诊断，用户不需要选择或管理目录。
内置示例有不可被模型改写的断言测试。普通消息没有测试入口时明确标注仅编译通过。

每次模型任务使用一个独立 Python 子进程，一次只运行一个任务，防止模型并发占满内存。
原生崩溃和 900 秒任务上限被单独报告。停止任务时 POSIX 终止自己的进程组，Windows 使用 Job Object；
这些生命周期管理不等同于文件或网络权限沙箱。

## 测试

准备机需要 Python 3.9+、pip 与 JDK。测试不依赖真实模型：

```console
python -m unittest discover -s tests -v
```

- test_core：提取器、路径检查、真实编译、断言与运行超时。
- test_agent：三种模式、四次修复上限、上下文预算、模型切换与人工测试保护。
- test_packaging：wheel 标签/哈希、目标依赖关系、便携 Python 与下载校验。
- test_web：聊天续写、HTTP 请求校验、历史记录、模型进程异常、超时与取消。
- test_release：源码包边界、模型选择、排除聊天记录、ZIP 内容与摘要。
- test_docker：Docker 引擎检测、安装前置条件、下载校验、离线行为、挂载范围与资源归属；不实际安装 Docker。

Docker 模式见 [Docker 说明](../usb_dist/DOCKER.md)。Dockerfile 使用单独的 Linux CPU 依赖，默认不复制本机 libs/models/workspace。
Container workflow 单独验证原生 Linux amd64 镜像和真实模型；这不等于 Windows 机房的 Docker Desktop 安装已获验证。

GUI 的 API 仅绑定 127.0.0.1，检查 Host/Origin 与每次启动新建的页面令牌；无跨域 API。
静态资源采用固定白名单，不能浏览 models、libs 或任意本机路径。
服务用于单机 GUI，不部署为公共网站。

## macOS 本机模型开发环境

Windows wheel 不能在 macOS 导入。使用独立目录，例如 `.dev/`，不要改变交付的 Windows libs。
下面步骤需要一个具备 pip 的 macOS Python（本项目实际模型验证使用 3.12）：

```console
python3 -m pip install --target .dev/libs --only-binary=:all: llama-cpp-python==0.3.38 --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu
python3 -c "from pathlib import Path; import shutil; b=Path('.dev'); b.mkdir(exist_ok=True); shutil.copy2('usb_dist/config.json',b/'config.json'); (b/'models').symlink_to(Path('usb_dist/models').resolve(),target_is_directory=True)"
python3 -I -S usb_dist/web_server.py --bundle .dev --no-browser
```

CPU wheel 是否支持当前系统与解释器由下载结果决定；缺 wheel 时不会退回本地 C/C++ 编译。
目录已存在时不要重复创建 models 链接。模型仍由项目根目录 download_models.py 下载。
对首次准备的开发依赖，先实际完成模型加载、代码生成与 Java 编译测试；不要用静态文件存在代表推理已验证。

Windows 上从源码目录启动 GUI：

```console
usb_dist\runtime\python311\python.exe -I -S usb_dist\web_server.py
```

更改 Python 服务后需重启；修改静态文件后刷新页面。保存页面前不要将开发机路径或对话记录加入 Git。

## CLI 示例

在 usb_dist 目录中：

```console
run_cli.bat --list-models
run_cli.bat --model fallback --mode generate --prompt "实现 Animal、Lion、Fish，演示继承和多态"
run_cli.bat --mode fill --source BankAccount.java --test Client.java --main-class Client --prompt "完成存款逻辑"
```

源文件的相对路径基于 config.json 中的 workspace_dir。GUI 不要求这些参数，直接粘贴代码即可。
