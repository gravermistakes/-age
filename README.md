# Agentic IDE (Local GGUF, No API)

A local-first agentic IDE that runs directly against GGUF models stored on your machine.

- No API usage
- No remote inference
- Supports CLI and GUI modes
- Loads extra tools directly from a local JSON file (no MCP server required)

## Install

```bash
pip install -r requirements.txt
```

## Run (CLI)

```bash
python cli_ide.py --model /path/to/model.gguf --project .
```

## Run (GUI)

```bash
python cli_ide.py --model /path/to/model.gguf --project . --gui
```

## Optional Flags

```bash
python cli_ide.py \
  --model /path/to/model.gguf \
  --project . \
  --ctx-size 8192 \
  --threads 8 \
  --gpu-layers 35 \
  --tools-file ./tools.example.json
```

### Sandboxing behavior

By default the app is **not sandboxed** (as requested), so tools can read/write files outside `--project` if absolute paths are provided.

Use `--sandboxed` to restrict file operations to `--project`.

## Direct tool loading from file

Pass `--tools-file` with a JSON list of tool definitions:

```json
[
  {
    "name": "ripgrep",
    "description": "Search text quickly",
    "command_template": "rg --line-number {query} {path}"
  },
  {
    "name": "pytest_one",
    "description": "Run one test path",
    "command_template": "pytest -q {target}"
  }
]
```

In GUI mode, you can also load tool files from the **Load Tool File** button.

## Built-in tools

- `read_file(path)`
- `write_file(path, content)`
- `list_dir(path)`
- `run_shell(command)`

`run_shell` executes directly through the local shell.

## Android / APK build (local model, no API)

This repo now includes a Kivy GUI backend for Android packaging.

### Run Kivy GUI on desktop

```bash
python cli_ide.py --model /path/to/model.gguf --project . --gui --gui-backend kivy
```

### Build APK with Buildozer

1. Install build tooling (Linux host):
```bash
pip install buildozer cython
```
2. Build debug APK:
```bash
buildozer android debug
```
3. Install to device:
```bash
buildozer android deploy run
```

APK entrypoint is `main.py` and reads:
- `GGUF_MODEL` (default `/sdcard/Download/model.gguf`)
- `GGUF_PROJECT` (default `/sdcard`)
- `GGUF_TOOLS_FILE` (optional)

> Note: `llama-cpp-python` on Android may require device-specific NDK/toolchain tuning.
