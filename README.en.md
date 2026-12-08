# Agent in Computer Room

A portable, general-purpose **offline text chatbot** for Windows 11 x64 CPU-only computers. Ask about learning, writing, translation, calculations or programming. Replies appear in a simple chat interface with streaming, conversation history, code blocks and copy buttons.

[中文](README.md) · [Releases](https://github.com/kamisatoayakaaaa/agentincomputerroom/releases)

Copy the entire prepared `agentincomputerroom-0.6.0` folder to a writable location such as the desktop, then double-click `run.bat`. The USB drive is no longer required after copying. The complete local bundle includes Python 3.11 x64, native dependencies, models and an optional portable JDK. Ordinary chat requires neither Java nor Docker and does not execute generated code.

The GitHub Windows release ZIP includes the runtime but excludes GGUF weights. On an internet-connected preparation computer, run `prepare_models.bat` for the default 4B model, `prepare_models.bat fallback` for 2B, or `prepare_models.bat all`. After the verified download, move the complete folder to the offline computer. GitHub's source ZIP is not a ready-to-run distribution.

| Model | GGUF size | Intended use |
|---|---:|---|
| Qwen3.5-4B Q4_K_M | 3.03 GB | Default in the complete bundle; 16 GB RAM preferred |
| Qwen3.5-2B Q4_K_M | 1.28 GB | Lower-memory or faster use; weaker answer quality |

An AVX2/FMA/F16C-capable x64 CPU is required. Defaults: CPU only, 4 threads, 4096-token context, up to 2048 output tokens, non-thinking mode, temperature 0.3. Older complete conversation turns may be omitted to fit context; the current input is never silently cut. Truncated outputs are labelled. Small models can make factual, arithmetic and formatting mistakes: 2B failed a simple multiplication during development testing.

The UI runs at `http://127.0.0.1:8765`. Use `run.bat --port 8766` if needed. Closing the terminal stops the service; closing only the browser does not. Conversations remain under `workspace/chat/`. Text-only use is supported; there is no vision upload, speech or live web search.

- `run_cli.bat`: terminal chat (`/new`, `/model primary`, `/model fallback`, `/exit`).
- `check_env.bat`: runtime/import checks without loading a model.
- `validate.bat`: integrity and real-model checks.
- `run_docker.bat`: optional Docker mode, subject to Docker/WSL requirements.
- `runtime\python311\python.exe -B -X utf8 -I -S src\main.py --help`: optional legacy Java workflow.

Build and test instructions are in [DEPLOYMENT.md](usb_dist/DEPLOYMENT.md) and [RELEASING.md](docs/RELEASING.md). Tests use `unittest`; most require no model, while Java integration tests need a JDK. Windows CI and developer-machine results are recorded separately and do not establish performance or policy compatibility on the physical classroom PC.

The application uses the Python standard library, local HTML/CSS/JS and bundle-local `llama-cpp-python`. No remote API, CDN, global package installation or administrator access is required at runtime. Dependency packages contain no extra EXE; the bundled Python and JDK are explicit runtime exceptions. See [third-party notices](THIRD_PARTY_NOTICES.md).
