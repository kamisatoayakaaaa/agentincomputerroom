# 打包与 GitHub 发布

源仓库名为 `agentincomputerroom`。源码与可执行运行包分开交付。

## 构建

先完成依赖、模型、便携 Python、便携 JDK（`python bootstrap_jdk.py`）准备和测试，再执行：

```console
python package_release.py --windows --full --docker-starter
```

脚本生成源码包，并在 Windows 包生成前检查依赖/解释器/模型完整性，可产生以下 ZIP：

| 文件 | 内容 | 用途 |
|---|---|---|
| agentincomputerroom-VERSION-source.zip | 源码、GUI 静态文件、示例、测试、文档 | GitHub 源码交付 |
| agentincomputerroom-VERSION-windows-x64-py311.zip | GUI、Windows 依赖、便携 Python/JDK、准备脚本 | GitHub Release 附件；联网准备模型后使用 |
| agentincomputerroom-VERSION-windows-x64-py311-full.zip | 上述内容及两款 GGUF | 本地 U 盘部署 |
| agentincomputerroom-VERSION-docker-starter.zip | 检测/安装/下载脚本及说明 | 使用已有 Python 自动准备 Docker 版 |

每个 ZIP 完成 CRC 校验，SHA-256 与大小记录在 dist/release-manifest.json 和 SHA256SUMS.txt。
权重按原文件存储，避免无收益的重复压缩。`--windows` / `--full` 省略时只生成源码 ZIP。

完整包超过 GitHub Release **单附件 2 GiB** 上限，因此上传无模型 Windows 包即可。
模型由下载器从官方固定版本仓库获取。参见 [GitHub Release 限制](https://docs.github.com/en/repositories/releasing-projects-on-github/about-releases)。

## 发布边界

源码打包采用明确白名单，不依赖单纯的 `.gitignore`：

- 包含应用源码、测试、示例、静态资源、准备脚本、说明与 CI。
- 排除模型、第三方原生依赖、便携解释器、wheel 缓存、运行记录、对话和本机报告。
- 不携带配置过的本机解释器绝对路径。
- 原始依赖/模型的哈希与许可证保留在运行包中。

不要把整个工作目录直接上传 GitHub。原生库与模型也不需要 Git LFS。

## Docker 镜像附件

镜像不依赖私有镜像仓库登录，作为本仓库对应版本 Release 的 `agentincomputerroom-VERSION-linux-amd64.tar.gz` 和 `docker-image.json` 附件提供。
镜像不包含 GGUF 或聊天记录，下载器核对压缩包 SHA-256 和导入后的镜像层/启动配置摘要。
发布清单额外记录构建时 image ID；由于 classic/containerd 引擎的 ID 表示可能不同，不将其作为跨引擎内容判断依据。

发布时先准备对应 VERSION 的 Release 草稿，再运行 GitHub Actions 的 **Container** workflow，选择 `publish_release=true`。
该流程在原生 Linux amd64 runner 构建镜像，下载已校验的 1.5B 模型，完成真实聊天/编译验收后导出并上传镜像。
**Release bundles** workflow 可在 GitHub 上重新准备 Windows 依赖、便携 Python/JDK，打包并上传源码、Docker 入口和 Windows 运行包及校验值。
此流程只向已存在的发行草稿上传，不直接修改已公开的发行版。ZIP 字节摘要以这一次构建附带的清单为准。
确认 Windows/Ubuntu 单元测试、Container 流程及全部附件通过后，再公开该 Release。
`docker/export_image.py` 只负责导出，不代替真实容器验收。不得把未验证镜像标记成已通过。

## 发布验证

发布前运行全部 unittest，执行真实模型聊天测试，并核对 ZIP 清单。
GitHub Actions 在 Windows 与 Ubuntu 上使用 Python 3.11 / JDK 17 执行不依赖真实模型的测试。
CI 的 Windows 测试涵盖 HTTP 与进程生命周期；不加载 GGUF，所以不代替机房 DLL、AVX2、性能及执行策略验收。

目标机步骤见 [DEPLOYMENT.md](../usb_dist/DEPLOYMENT.md)。Windows GUI 应另外检查：
run.bat 能打开页面、中文输入可用、补全结果可复制、停止任务有效、刷新后历史可读。
