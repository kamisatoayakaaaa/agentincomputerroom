# 通用模型选择与验收范围

截至 2026-12-08，官方公开的 Qwen4 小激活量型号是 [Qwen4-35B-A3B](https://huggingface.co/Qwen/Qwen4-35B-A3B)。A3B 是每次计算激活约 3B 参数，不代表权重只有 3B；它还有 35B 主体及额外模块，不适合作为本项目 8–16 GB 机房 CPU 小模型。因此本版选用 Qwen3.5 通用小模型。

| 配置 | 官方基础模型 | GGUF 转换来源 | Q4_K_M 文件字节数 |
|---|---|---|---:|
| primary | [Qwen3.5-4B](https://huggingface.co/Qwen/Qwen3.5-4B) | [ggml-org](https://huggingface.co/ggml-org/Qwen3.5-4B-GGUF) | 3,032,091,584 |
| fallback | [Qwen3.5-2B](https://huggingface.co/Qwen/Qwen3.5-2B) | [Unsloth](https://huggingface.co/unsloth/Qwen3.5-2B-GGUF) | 1,280,835,840 |

GGUF 来自所列转换者，不冒称 Qwen 官方量化发布。下载器固定转换仓库及基础模型的 commit，校验 LFS SHA-256，并保留基础模型 Apache-2.0 许可证、模型卡及转换说明。这里只加载文本模型，不加载视觉投影器。

使用官方模板的文本分支和 `enable_thinking=false` 对应的生成前缀。最终应用参数为 temperature 0.3、top_p 0.8、top_k 20、min_p 0、presence_penalty 0、repeat_penalty 1.05；这是本项目针对直接回答和内容保留的选择，不声称等同于官方基准设置。

## 可复核的检查及参考答案

验收会记录每项原始问题、模型回答、参考答案、判定及耗时。下面都是项目自拟参考解答，不是教师答案。

| 检查 | 问题 | 参考答案 / 判定 |
|---|---|---|
| 计算与格式 | 只给出 17 × 23 的整数结果 | `391`；17×20 + 17×3 = 340 + 51 = 391。实际检查要求只输出整数 |
| 常识 | 法国首都，中文城市名 | 巴黎 |
| 翻译 | The meeting is tomorrow. | 会议在明天举行。允许“明天开会”等等价表达 |
| 写作 | 一句不超过 50 字的礼貌邮件开场，请老师确认会议时间 | 老师您好，请问您方便确认一下会议时间吗？ |
| 编程 | Python 函数去重且保持顺序 | 见下方完整参考代码；执行三个断言 |
| 多轮上下文 | 前一轮告知项目代号“青竹47”，下一轮追问代号 | 青竹47；内容检查忽略模型在中文与数字之间插入的空格，因此不代表标识符逐字复制测试通过 |

```python
def unique(items):
    result = []
    for item in items:
        if item not in result:
            result.append(item)
    return result

assert unique([3, 1, 3, 2, 1]) == [3, 1, 2]
assert unique([]) == []
assert unique(["a", "b", "a"]) == ["a", "b"]
print("PYTHON OK")
```

预期输出：`PYTHON OK`。验收器只在这条固定编程测试中运行受限格式的模型代码；正常聊天不会执行代码。

## 如何理解结果

- `ok` / `windows_accepted`：完整性、原生库加载、所选模型实际生成和运行流程是否成功。
- `quality_ok` 与每项 `cases[].ok`：这组样例是否满足内容要求。运行成功而内容错误，会保留失败，不能写成质量通过。
- Windows CI 的默认 4B 模型必须通过上述内容检查才能生成可发行的整包验收记录；2B 质量结果如实保留。
- 开发机测试中，4B 正确回答了乘法；2B 曾输出 `471`，也曾给出正确结果但违反“只输出整数”的格式要求。两者都曾把“青竹47”写成“青竹 47”。
- 六项检查是功能抽查，不是覆盖所有领域的能力基准。不同硬件的速度和浮点执行路径可能不同，实际表现以目标机为准。

完整 U 盘目录的 `validation/` 保存发布时的 Windows CI 证据；`validate.bat` 会另建本机验收记录，不覆盖原始发布证据。开发机和 CI 均不能代替八代 i5 实机的最终运行检查。
