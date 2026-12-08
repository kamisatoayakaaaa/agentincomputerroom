# 发行流程

源码、Windows 运行环境和模型分开管理。不要上传工作目录、聊天记录、机房材料或本机路径。

## 1. 自动验证

- `Tests`：Windows 与 Ubuntu，Python 3.11，运行不依赖真实模型的 unittest；Java 遗留功能有实际 JDK 集成检查。
- `Windows AVX2 compatibility wheel`：构建固定 llama-cpp-python 版本及其 llama.cpp 子模块。关闭 native tuning、AVX-512、VNNI、AMX、OpenMP；ClangCL 明确使用 Haswell 指令范围。审计 DLL 指令并实际加载 Qwen3.5 2B。构建证据随 wheel 上传。
- `Windows portable acceptance`：输入成功 wheel run ID。Linux 准备任务先下载并校验两款模型，通过只保留一天的 Actions artifact 交给 Windows，避免 Windows 下载链路慢造成长时间等待。Windows 再次校验模型，准备完整依赖、MSVC DLL 和自带 Python/JDK，移到中文带空格目录，去掉系统 Python/Java 的 PATH，执行 `run.bat`、基础检查、模型验收和真实网页追问。输出 `windows-portable-validated` artifact。
- `Container`：原生 Linux amd64 上构建并进行实际通用聊天测试；仅在已有对应版本草稿时上传导出的镜像。

Windows 便携测试分别记录运行兼容性和回答质量；默认 4B 要通过六项内容检查。2B 的失败样例保留。CI 不代表物理机房电脑的速度、执行策略或真实 CPU 验收。

## 2. 从已验证组件组装

下载成功的 `windows-portable-validated` artifact，其中包含 `validated-libs.zip`、`validated-python311.zip` 和 `windows-portable.json`。在与该测试应用版本一致的源码目录执行：

```console
python bootstrap_jdk.py
python download_models.py --model all --output .build/general-models
python assemble_portable.py --validation-dir .build/windows-validation --jdk-bundle usb_dist --model-dir .build/general-models --output dist/agentincomputerroom-0.6.0
python package_release.py --bundle dist/agentincomputerroom-0.6.0 --windows --docker-starter --output dist/release-0.6.0
```

`assemble_portable.py` 拒绝覆盖已有目录，核对验收组件 SHA-256、应用代码/配置哈希、便携 JDK 和模型清单。输出清洁目录及 `delivery-manifest.json`；不包含聊天记录、准备机解释器路径、安装器、缓存和其他材料。文档可以更新，测试覆盖的代码或配置变更必须重新进行 Windows 验收。

`package_release.py` 默认生成源码 ZIP；`--windows` 加上无模型 Windows ZIP，`--docker-starter` 加 Docker 启动包。`--bundle` 指定已组装的目录，避免误打开发目录内的旧 libs。完整 U 盘交付直接使用目录，不依赖一个巨大的压缩包。只有需要本地归档时才使用 `--full`；GitHub 发行采用无模型包和固定模型下载器。

## 3. 发布检查

先建立目标版本 Release 草稿。准备并核对以下附件：

- 源码 ZIP、Windows x64/py311 无模型 ZIP、Docker starter ZIP。
- 本次真实测试的 AVX2 wheel，以及构建参数/指令审计证据。
- Linux amd64 镜像压缩包和 `docker-image.json`，由成功的 Container 任务生成。
- `release-manifest.json`、`SHA256SUMS.txt`、精简验收报告。

`build_libs.py` 中的兼容 wheel URL 和摘要必须与实际发布附件一致。不能把“同名 0.3.38”当作同一个二进制文件。

确认附件下载成功、大小和 SHA-256 一致，且 Windows/Ubuntu 测试、Windows 便携测试、Container 测试全部完成后，再公开发行版。不得覆盖旧版本的公开附件来冒充新版本。

复制 U 盘时按目录清单比较已存在文件，只更换本项目拥有的版本；用户聊天记录另行保留，不触及其他课程材料。复制结束后在 U 盘端重新核对全部清单文件，等待写入结束后才说明同步完成。FAT 文件系统不能保存超过单文件上限的压缩包；当前两个 GGUF 都分别小于 4 GiB。
