# Phase 2 live headless smoke

- Command: `dsh --profile neuron-test --json "Reply with the single word OK."`
- Result: exit 0; final text `OK`
- Session: `session-e844287b-ac8b-42a3-aec7-df9b41c3104a`
- Tool header: 33 tools, including all 8 `neuron_*` tools
- Usage: `inputTokens=12767`, `outputTokens=2`, `totalTokens=12769`
- Model listing warning: `api.deepseek.com/models` was unreachable; DSH fell back to its bundled catalog. The model call still succeeded.
- Credentials: the local DSH credential store's `DEEPSEEK_API_KEY` reference was provided to the launching process via the `DEEPSEEK_API_KEY` environment variable. No credential value is stored in this repository.
- Raw evidence: `phase2-live-smoke.jsonl`, `phase2-live-smoke.stderr.txt`
