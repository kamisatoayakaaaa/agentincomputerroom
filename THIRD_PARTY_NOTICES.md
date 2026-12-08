# 第三方组件与许可记录

项目源码尚未指定统一的开源许可证。第三方组件和模型不因此改变原有许可；准备与发行时应保留其许可证。

| 组件 | 来源与许可位置 |
|---|---|
| Python 3.11.9 嵌入式发行版 | [Python 官方发行页面](https://www.python.org/downloads/release/python-3119/)，运行包保留 runtime/python311/LICENSE.txt |
| Eclipse Temurin OpenJDK 17.0.21.1+2 Windows x64 | [官方发布](https://github.com/adoptium/temurin17-binaries/releases/tag/jdk-17.0.21.1%2B2)，保留 runtime/jdk17/legal/、NOTICE 与 lib/src.zip；依各模块的 GPLv2 / Classpath Exception 及其他组件许可证分发 |
| llama-cpp-python | [官方仓库](https://github.com/abetlen/llama-cpp-python)，wheel 许可证保留在 libs 的 dist-info 目录中 |
| NumPy / Jinja2 / MarkupSafe / diskcache / typing_extensions | 来源为 PyPI wheel；许可证与 dist-info 元数据随依赖保留 |
| Qwen3.5-2B | [Qwen 官方基础模型](https://huggingface.co/Qwen/Qwen3.5-2B)，[Unsloth GGUF 转换](https://huggingface.co/unsloth/Qwen3.5-2B-GGUF)；保留同名 LICENSE、MODEL_CARD、QUANTIZATION 文件 |
| Qwen3.5-4B | [Qwen 官方基础模型](https://huggingface.co/Qwen/Qwen3.5-4B)，[ggml-org GGUF 转换](https://huggingface.co/ggml-org/Qwen3.5-4B-GGUF)；保留同名 LICENSE、MODEL_CARD、QUANTIZATION 文件 |
| Docker 模式的 Python / Debian / OpenJDK | 镜像基于 Docker Official Image `python:3.11-slim-bookworm`，系统软件许可记录保留于镜像 `/usr/share/doc`；Python 和 wheel 许可随各自发行文件保留 |
| Docker Desktop（可选，独立安装） | [Docker 官方安装说明及协议入口](https://docs.docker.com/desktop/setup/install/windows-install/)，下载器不改变其许可证，默认由使用者在官方窗口接受协议 |

两款当前基础模型采用 Apache-2.0；请保留并阅读随包的完整许可。旧 Qwen2.5-Coder 下载配置仅用于旧版维护，其许可仍以各自模型文件为准。GitHub 源码和无模型 Windows 发行包不包含 GGUF 权重，
下载由使用者在联网准备阶段完成。完整 U 盘包仅在本地构建，保留模型许可证与校验清单。

可选的 MSVC DLL 通过 `--runtime-dll-dir` 添加，须来自适用的官方 x64 运行库目录。
分发条件以 [Microsoft 运行库说明](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files) 为准。

MSVC 运行库由 `bootstrap_msvc.py` 校验并提取，保留来源清单与 Microsoft 许可。安装器仅用于准备阶段的校验与解包，不执行、不进入运行包。
本项目 AVX2 wheel 是依据上游 MIT 许可构建的发行文件，包含 llama.cpp/ggml 及各第三方许可，不能仅复制 DLL 而删除 dist-info/license。
