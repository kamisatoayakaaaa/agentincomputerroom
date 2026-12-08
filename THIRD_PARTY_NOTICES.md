# 第三方组件与许可记录

项目源码尚未指定统一的开源许可证。第三方组件和模型不因此改变原有许可；准备与发行时应保留其许可证。

| 组件 | 来源与许可位置 |
|---|---|
| Python 3.11.9 嵌入式发行版 | [Python 官方发行页面](https://www.python.org/downloads/release/python-3119/)，运行包保留 runtime/python311/LICENSE.txt |
| Eclipse Temurin OpenJDK 17.0.21.1+2 Windows x64 | [官方发布](https://github.com/adoptium/temurin17-binaries/releases/tag/jdk-17.0.21.1%2B2)，保留 runtime/jdk17/legal/、NOTICE 与 lib/src.zip；依各模块的 GPLv2 / Classpath Exception 及其他组件许可证分发 |
| llama-cpp-python | [官方仓库](https://github.com/abetlen/llama-cpp-python)，wheel 许可证保留在 libs 的 dist-info 目录中 |
| NumPy / Jinja2 / MarkupSafe / diskcache / typing_extensions | 来源为 PyPI wheel；许可证与 dist-info 元数据随依赖保留 |
| Qwen2.5-Coder-1.5B-Instruct-GGUF | [官方模型仓库](https://huggingface.co/Qwen/Qwen2.5-Coder-1.5B-Instruct-GGUF)，下载器保留 fallback.LICENSE.txt 与 MODEL_CARD.md |
| Qwen2.5-Coder-3B-Instruct-GGUF | [官方模型仓库](https://huggingface.co/Qwen/Qwen2.5-Coder-3B-Instruct-GGUF)，下载器保留 primary.LICENSE.txt 与 MODEL_CARD.md |
| Docker 模式的 Python / Debian / OpenJDK | 镜像基于 Docker Official Image `python:3.11-slim-bookworm`，系统软件许可记录保留于镜像 `/usr/share/doc`；Python 和 wheel 许可随各自发行文件保留 |
| Docker Desktop（可选，独立安装） | [Docker 官方安装说明及协议入口](https://docs.docker.com/desktop/setup/install/windows-install/)，下载器不改变其许可证，默认由使用者在官方窗口接受协议 |

两款模型的许可证不同，请阅读各自文件。GitHub 源码和无模型 Windows 发行包不包含 GGUF 权重，
下载由使用者在联网准备阶段完成。完整 U 盘包仅在本地构建，保留模型许可证与校验清单。

可选的 MSVC DLL 通过 `--runtime-dll-dir` 添加，须来自适用的官方 x64 运行库目录。
分发条件以 [Microsoft 运行库说明](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files) 为准。
