# 机房 Agent · 本地 Java 聊天界面

这个目录是可复制的运行包。GUI 是默认入口，无需安装桌面应用或前端工具。

若选择 Docker，双击 **run_docker.bat** 自动检测并准备容器环境，详见 [Docker 安装与离线启动](DOCKER.md)。
下方 `run.bat` 仍是直接运行模式。

## 启动

1. 将整个目录复制到本机可写位置，保留目录结构。
2. 双击 **run.bat**。浏览器会打开 `http://127.0.0.1:8765`。
3. 粘贴题目或 Java 代码，选择模型并发送。完整代码直接出现在回复中，点击“复制代码”即可使用。

窗口保持运行即可继续聊天。关闭启动窗口或按 Ctrl+C 会停止服务。
同一对话可以继续修改上轮程序；换题建议点击“新对话”。
Enter 发送，Shift + Enter 换行。支持停止生成，刷新页面后可以查看历史对话。

默认使用 1.5B 模型，也可以选择 3B；任务模式默认自动判断，需要时可明确选择补全、生成或修复。
默认最多 4 次自动修复。没有测试入口时显示“仅编译通过”，不把它当作逻辑测试通过。

完整便携包包含 `runtime/python311/` 和 `runtime/jdk17/`，无需机房预装 Python 或 JDK。默认配置会按当前文件夹位置使用随包 `java.exe` / `javac.exe`，换盘符后仍有效；不修改系统 PATH 或 JAVA_HOME。

## 不带模型的 Windows 发行包

GitHub 上的 Windows 运行包包含依赖和便携 Python，不包含 GGUF。先在有网的电脑打开该目录，执行：

```console
runtime\python311\python.exe -I -S download_models.py --output models --model fallback
```

需要两款模型时把最后的 `fallback` 换为 `all`。下载器只从固定版本的 Qwen 官方仓库获取文件，
完成 SHA-256 校验后才启用模型。下载完成后，运行阶段不需要联网。
项目源码目录中的下载脚本位于上一级，请从项目根目录按主 README 执行。

## 条件与验收

- Windows 11 x64、Python 3.11 x64、JDK 17，CPU 支持 AVX2。Python 和 JDK 可由完整包携带。
- 8 GB 机器优先选择 1.5B；3B 建议 16 GB 内存。
- 允许的 EXE 为用户授权的便携 `python.exe` 和通过官方 SHA-256 校验、清单登记的 JDK 工具，不携带独立模型服务程序。
- 若目录没有 `runtime/jdk17/`，在联网准备机运行 `python bootstrap_jdk.py` 后再复制；配置了显式 Java 路径时，优先使用该配置。
- 若缺少 MSVCP140 / VCOMP140，应在准备阶段补齐适用的 x64 运行库，见 [DEPLOYMENT.md](DEPLOYMENT.md)。

```console
runtime\python311\python.exe -I -S check_env.py
runtime\python311\python.exe -I -S verify_bundle.py --check-runtime --models fallback
runtime\python311\python.exe -I -S acceptance.py --model fallback
```

使用系统 Python 时，可把上面的解释器路径换为预装 3.11 x64 的绝对路径。
端口被占用时运行 `run.bat --port 8766`。CLI 备用入口为 `run_cli.bat`。

服务只监听本机地址；不要将它代理到公网。Java 代码以当前用户身份执行，因此仅运行可信题目和代码。
对话、模型输出和编译中间记录保留在本机 workspace 中，不会自动上传。
