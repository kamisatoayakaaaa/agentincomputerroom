# Windows CPU 兼容与旧补充包说明

`0xC000001D`（有符号返回码 `-1073741795`）表示非法指令，不能一律解释成缺少 Python 或缺少 DLL。静态发现 AVX-512 指令也不单独证明程序会在旧 CPU 上执行它；有些上游库包含受运行时检查保护的分支。

## 0.6.0 完整包

直接使用完整的 `agentincomputerroom-0.6.0` 目录，复制到桌面后双击 `run.bat`，无需另装旧补充包。它包含官方便携 Python 3.11、私有 MSVC DLL 和本项目编译的 llama-cpp-python 0.3.38。

本项目通过 ClangCL `-march=haswell` 构建 CPU 库，禁用 native tuning、AVX-512、AVX-VNNI、AMX 和预编译的 MSVC STL 向量算法。对五个推理 DLL 的反汇编检查未发现可解码的 EVEX/AVX-512 指令，并在 Windows CI 中实际加载 Qwen3.5-2B 生成了回答。完整包还接受单独的 Windows 便携与 4B 模型验收。

构建工作流为 `.github/workflows/cpu-compat.yml`。wheel 的固定 SHA-256、CMake 配置、上游提交、指令检查和模型加载报告随包保留于 `libs/manifest.json`、`libs/cpu-build.json` 和 `libs/build-evidence/`。整包验收结果位于 `validation/`。

Windows CI 不等同于用户那台八代 i5 的实际验收。如果目标机仍报错，运行 `check_env.bat`，保留启动窗口及 `workspace/chat/` 中对应任务的错误日志；不要把不同版本的 libs 混在一起。

## 0.5.0 加急补充包（历史记录）

当时交付的 `python311-support` 使用上游 0.3.2 cp311-win_amd64 wheel，按用户加急要求跳过了真实模型测试。其实际来源和静态检查范围保留在原补充包 `build-evidence/build-report.json`。这个旧版本面向 Qwen2.5-Coder，不支持新版 Qwen3.5 架构；不要用它覆盖 0.6.0。

旧 `repair_and_start.bat` 会备份并替换旧包的 Python/依赖，保留旧配置、模型、JDK 和聊天记录。`build_support_kit.py` 保留供维护历史安装使用，当前推荐交付经过整体验证的新目录。
