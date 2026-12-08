# Agent in Computer Room

A local, offline Java coding chatbot for CPU-only Windows computers. Paste an assignment or Java source,
get complete code in the conversation, and copy it directly. The default GUI runs in your browser.

[中文使用说明](README.md)

![Local Java chat interface](docs/images/chat-home.jpg)

## Features

- A simple chat interface: follow-up edits, local conversation history, streaming output and copy buttons.
- Java completion, 1–4-file program generation, and compiler-guided repair.
- Initial generation plus at most four repair attempts, with UTF-8 javac and optional Java assertions.
- Local Qwen2.5-Coder 1.5B / 3B GGUF models through llama-cpp-python, CPU only.
- Python standard-library HTTP server and local HTML/CSS/JS; no Node, CDN, cloud API or separate model server.
- Windows x64 dependency packaging, integrity manifests, optional portable Python 3.11, and deployment checks.

## Docker quick start

Download the current `docker-starter.zip` from Releases and run **run_docker.bat** with an existing Python 3.9+.
It checks the local Docker engine, prepares a verified Linux amd64 image with Python/JDK/CPU dependencies,
downloads the verified fallback model when needed, and opens the same chat GUI.
On eligible Windows x64 machines it can download the pinned official Docker Desktop installer and install per user.
WSL/virtualization prerequisites may require an administrator; the script does not elevate, reboot or silently accept Docker terms.
Use `--check` for read-only detection and `--offline --image-archive ...` with previously prepared files for offline deployment.
See the [Docker guide](usb_dist/DOCKER.md). The native Windows path below remains available.

## Windows native quick start

Download the Windows package from Releases, extract it to a writable folder, and obtain a model on an online preparation computer:

```console
runtime\python311\python.exe -I -S download_models.py --output models --model fallback
run.bat
```

Open `http://127.0.0.1:8765` if the browser does not open automatically. Paste your task and send it.
Use Shift+Enter for a new line. `run_cli.bat` preserves the optional CLI.
The Windows runtime ZIP excludes model weights; the preparation scripts download pinned official files and verify SHA-256.

To prepare from source on a machine with Python 3.9+ and pip:

```console
python bootstrap_python.py --portable
python bootstrap_jdk.py
python build_libs.py --python-version 3.11
python download_models.py --model all
python usb_dist/verify_bundle.py --models all
```

When preparing Windows Python on macOS/Linux, add `--prepare-only` to the first command.
Copy all of `usb_dist` to the Windows machine. On Windows the default Java configuration automatically uses `runtime/jdk17`, so no machine Java installation, PATH or JAVA_HOME setup is needed. Explicit Java paths still take precedence. Prepare the compatible x64 MSVC DLLs for the inference library as described in DEPLOYMENT.md. The older published v0.5.0 ZIP predates portable JDK support; rebuild from this source for a bundle with Java included.

## Validation and scope

```console
python -m unittest discover -s tests -v
python package_release.py --windows --full --docker-starter
```

Unit tests do not require a GGUF model. Integration tests use a local JDK; GUI tests use a temporary loopback server and fake workers.
The real 1.5B and 3B models have passed completion, OOP generation, and repair tests on a macOS CPU development host.
This does not establish Windows DLL/AVX2 or lab-machine acceptance. See [deployment](usb_dist/DEPLOYMENT.md) and [development](docs/DEVELOPMENT.md).

Only loopback requests are accepted. Generated Java runs with the current user's permissions; this is not an operating-system sandbox.
Model weights, native dependencies, Python binaries and conversation history are excluded from Git.
See [third-party notices](THIRD_PARTY_NOTICES.md). No project-wide open-source license has been selected yet.
