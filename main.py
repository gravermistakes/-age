#!/usr/bin/env python3
"""Android entrypoint for Buildozer/python-for-android."""

import os
import sys

from cli_ide import main


if __name__ == "__main__":
    model = os.environ.get("GGUF_MODEL", "/sdcard/Download/model.gguf")
    project = os.environ.get("GGUF_PROJECT", "/sdcard")
    tools = os.environ.get("GGUF_TOOLS_FILE", "")

    argv = ["cli_ide.py", "--model", model, "--project", project, "--gui", "--gui-backend", "kivy"]
    if tools:
        argv.extend(["--tools-file", tools])
    sys.argv = argv
    raise SystemExit(main())
