# 阶段 2 实时无头冒烟测试

- 命令：`dsh --profile neuron-test --json "Reply with the single word OK."`
- 结果：退出码 0；最终文本 `OK`
- 会话：`session-e844287b-ac8b-42a3-aec7-df9b41c3104a`
- 工具表头：33 个工具，包含全部 8 个 `neuron_*` 工具
- 用量：`inputTokens=12767`、`outputTokens=2`、`totalTokens=12769`
- 模型列表警告：`api.deepseek.com/models` 不可达；DSH 回退到内置目录。模型调用仍成功。
- 凭据：本地 DSH 凭据存储的 `DEEPSEEK_API_KEY` 引用通过 `DEEPSEEK_API_KEY` 环境变量提供给启动进程。仓库中不存储任何凭据值。
- 原始证据：`phase2-live-smoke.jsonl`、`phase2-live-smoke.stderr.txt`
