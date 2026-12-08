# Windows 八代酷睿 CPU 兼容修复

`0xC000001D`（有符号返回码 `-1073741795`）表示非法指令。原 Windows
llama-cpp-python 0.3.38 CPU wheel 的 `ggml-cpu.dll` 可见 AVX-512 指令；
不能把这类错误一律解释成缺少 Python。修复包显式禁用 native tuning、AVX-512、
AVX-VNNI、AMX，保留 AVX2/FMA/F16C，且完整替换 libs，避免残留同名旧 DLL。

用户操作见补充包 `README.txt`：把 `python311-support` 与原 Agent 文件夹
一起复制到桌面，关闭旧 Agent，双击 `repair_and_start.bat`。根据用户加急要求，脚本只
校验文件，跳过模型测试，直接备份旧 Python/依赖并替换；配置、模型、JDK、聊天记录保留。
以后直接运行 Agent 内的 `run.bat`，无需 U 盘。诊断入口为 `diagnose.bat`。

构建流程：

1. 运行 `.github/workflows/cpu-compat.yml`，下载 `windows-py311-avx2` 构建产物。
   工作流在 Windows x64 / Python 3.11 上验证 CMake 开关，并实际加载、生成 Qwen 1.5B。
2. 在新的 wheelhouse 中用产物 wheel 替换 llama-cpp-python；其余依赖仍用匹配
   Python 3.11 / win_amd64 的已固定 wheel。运行 `build_libs.py --offline`，传入该
   wheelhouse、独立 output 和准备好的私有 MSVC DLL 目录。
3. 保留运行库许可证、来源记录，重新封存 libs 清单。
4. 调用 `build_support_kit.py --bundle 完整Agent --libs 新libs --evidence 构建产物目录
   --output python311-support`。此步骤检查 Windows 测试报告中的 wheel SHA-256
   是否与 libs 清单一致，随后生成压缩 payload 和便携 Python 启动入口。

构建机测试不能替代机房电脑测试。可选 `--test-model` 在替换前通过独立子进程测试本机 CPU、
DLL 和真实模型，失败保留旧环境；默认快速安装不测试模型。日志在补充包内。文件哈希用于检测复制损坏，
补充包清单本身不是数字签名。

本次加急交付使用上游 0.3.2 cp311-win_amd64 官方 wheel；静态反汇编未发现已识别的 EVEX/AVX-512 指令。0.3.18 在扩展检查中仍发现 EVEX 指令，未交付。新编译的 0.3.38 因 CI 下载脚本输出编码异常未上传产物，也未交付。按用户要求，本次跳过真实模型测试；准确来源、wheel SHA-256 和检查范围见补充包 build-evidence/build-report.json。
