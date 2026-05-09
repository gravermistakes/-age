#!/usr/bin/env python3
"""Agentic CLI IDE powered by local GGUF models via llama.cpp."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any


BASE_TOOLS = ["read_file", "write_file", "list_dir", "run_shell"]


@dataclass
class ToolResult:
    ok: bool
    output: str


@dataclass
class CustomTool:
    name: str
    description: str
    command_template: str


class IDETools:
    def __init__(
        self,
        project_root: Path,
        sandboxed: bool = False,
        custom_tools: dict[str, CustomTool] | None = None,
    ) -> None:
        self.project_root = project_root.resolve()
        self.sandboxed = sandboxed
        self.custom_tools = custom_tools or {}

    @staticmethod
    def load_custom_tools(config_path: Path) -> dict[str, CustomTool]:
        payload = json.loads(config_path.read_text(encoding="utf-8"))
        if not isinstance(payload, list):
            raise ValueError("Tools file must be a JSON list")
        tools: dict[str, CustomTool] = {}
        for entry in payload:
            if not isinstance(entry, dict):
                raise ValueError("Each tool entry must be an object")
            tool = CustomTool(
                name=str(entry["name"]),
                description=str(entry.get("description", "")),
                command_template=str(entry["command_template"]),
            )
            tools[tool.name] = tool
        return tools

    def get_tool_descriptions(self) -> list[str]:
        rows = [
            "- read_file(path)",
            "- write_file(path, content)",
            "- list_dir(path)",
            "- run_shell(command)",
        ]
        for tool in sorted(self.custom_tools.values(), key=lambda item: item.name):
            rows.append(f"- {tool.name}(...) : {tool.description}")
        return rows

    def _resolve_path(self, raw_path: str) -> Path:
        candidate = Path(raw_path).expanduser()
        if not candidate.is_absolute():
            candidate = self.project_root / candidate
        candidate = candidate.resolve()
        if self.sandboxed and not str(candidate).startswith(str(self.project_root)):
            raise ValueError("Path escapes project root while sandboxed")
        return candidate

    def read_file(self, path: str) -> ToolResult:
        try:
            p = self._resolve_path(path)
            if not p.exists() or not p.is_file():
                return ToolResult(False, f"File not found: {p}")
            return ToolResult(True, p.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            return ToolResult(False, f"read_file error: {exc}")

    def write_file(self, path: str, content: str) -> ToolResult:
        try:
            p = self._resolve_path(path)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
            return ToolResult(True, f"Wrote {len(content)} bytes to {p}")
        except Exception as exc:  # noqa: BLE001
            return ToolResult(False, f"write_file error: {exc}")

    def list_dir(self, path: str = ".") -> ToolResult:
        try:
            p = self._resolve_path(path)
            if not p.exists() or not p.is_dir():
                return ToolResult(False, f"Directory not found: {p}")
            rows = []
            for item in sorted(p.iterdir(), key=lambda x: x.name.lower()):
                kind = "dir" if item.is_dir() else "file"
                rows.append(f"{kind:4} {item}")
            return ToolResult(True, "\n".join(rows) if rows else "<empty>")
        except Exception as exc:  # noqa: BLE001
            return ToolResult(False, f"list_dir error: {exc}")

    def run_shell(self, command: str) -> ToolResult:
        try:
            proc = subprocess.run(
                command,
                cwd=self.project_root,
                text=True,
                capture_output=True,
                timeout=240,
                check=False,
                shell=True,
            )
            payload = {
                "exit_code": proc.returncode,
                "stdout": proc.stdout.strip(),
                "stderr": proc.stderr.strip(),
            }
            return ToolResult(proc.returncode == 0, json.dumps(payload, ensure_ascii=False, indent=2))
        except Exception as exc:  # noqa: BLE001
            return ToolResult(False, f"run_shell error: {exc}")

    def run_custom_tool(self, tool_name: str, args: dict[str, Any]) -> ToolResult:
        if tool_name not in self.custom_tools:
            return ToolResult(False, f"Unknown custom tool: {tool_name}")
        tool = self.custom_tools[tool_name]

        def replacer(match: re.Match[str]) -> str:
            key = match.group(1)
            return str(args.get(key, ""))

        command = re.sub(r"\{([a-zA-Z0-9_]+)\}", replacer, tool.command_template)
        return self.run_shell(command)


def build_system_prompt(tools: IDETools) -> str:
    tool_lines = "\n".join(tools.get_tool_descriptions())
    return f"""You are an expert software engineering assistant running in a local IDE.
Use tools when needed.
When calling a tool, respond ONLY as JSON:
{{
  "tool": "tool_name",
  "args": {{ ... }}
}}
Available tools:
{tool_lines}
Rules:
- For normal responses, return plain text.
- For tool usage, return valid JSON only.
- Continue until enough context is gathered, then answer.
"""


class AgenticCLIIDE:
    def __init__(self, model: Any, tools: IDETools, tools_enabled: bool = True) -> None:
        self.model = model
        self.tools = tools
        self.tools_enabled = tools_enabled
        self.system_prompt = build_system_prompt(self.tools)
        self.history: list[dict[str, str]] = [{"role": "system", "content": self.system_prompt}]

    def reset(self) -> None:
        self.history = [{"role": "system", "content": self.system_prompt}]

    def _chat_once(self) -> str:
        resp = self.model.create_chat_completion(
            messages=self.history,
            temperature=0.2,
            top_p=0.9,
            max_tokens=1024,
        )
        return resp["choices"][0]["message"]["content"].strip()

    def _try_parse_tool(self, content: str) -> tuple[str, dict[str, Any]] | None:
        try:
            payload = json.loads(content)
        except json.JSONDecodeError:
            return None
        if not isinstance(payload, dict) or "tool" not in payload or "args" not in payload:
            return None
        if not isinstance(payload["tool"], str) or not isinstance(payload["args"], dict):
            return None
        return payload["tool"], payload["args"]

    def _run_tool(self, name: str, args: dict[str, Any]) -> ToolResult:
        dispatch = {
            "read_file": lambda: self.tools.read_file(str(args.get("path", ""))),
            "write_file": lambda: self.tools.write_file(
                str(args.get("path", "")), str(args.get("content", ""))
            ),
            "list_dir": lambda: self.tools.list_dir(str(args.get("path", "."))),
            "run_shell": lambda: self.tools.run_shell(str(args.get("command", ""))),
        }
        if name in dispatch:
            return dispatch[name]()
        if name in self.tools.custom_tools:
            return self.tools.run_custom_tool(name, args)
        return ToolResult(False, f"Unknown tool: {name}")

    def ask(self, user_prompt: str) -> str:
        self.history.append({"role": "user", "content": user_prompt})

        for _ in range(12):
            model_reply = self._chat_once()
            self.history.append({"role": "assistant", "content": model_reply})

            if not self.tools_enabled:
                return model_reply

            maybe_tool = self._try_parse_tool(model_reply)
            if maybe_tool is None:
                return model_reply

            tool_name, tool_args = maybe_tool
            result = self._run_tool(tool_name, tool_args)
            tool_feedback = (
                f"TOOL {tool_name} OK={result.ok}\n"
                f"OUTPUT:\n{result.output}\n"
                "If more tools are needed, emit JSON again. Otherwise give final answer."
            )
            self.history.append({"role": "user", "content": tool_feedback})

        return "Stopped after max tool iterations. Try refining the request."


class TkIDEGui:
    def __init__(self, ide: AgenticCLIIDE, root: Any) -> None:
        import tkinter as tk
        from tkinter import filedialog, scrolledtext

        self.ide = ide
        self.root = root
        self._tk = tk
        self._filedialog = filedialog
        self.root.title("Local GGUF Agentic IDE")
        self.output = scrolledtext.ScrolledText(root, wrap=tk.WORD, height=30, width=120)
        self.output.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        self.input = tk.Entry(root)
        self.input.pack(fill=tk.X, padx=10)
        self.input.bind("<Return>", self._on_send)
        btn_row = tk.Frame(root)
        btn_row.pack(fill=tk.X, padx=10, pady=10)
        tk.Button(btn_row, text="Send", command=self._send).pack(side=tk.LEFT)
        tk.Button(btn_row, text="Reset", command=self._reset).pack(side=tk.LEFT, padx=8)
        tk.Button(btn_row, text="Load Tool File", command=self._load_tool_file).pack(side=tk.LEFT, padx=8)
        self._append("System", "GUI mode ready. Prompts run on your local GGUF model.")

    def _append(self, role: str, content: str) -> None:
        self.output.insert(self._tk.END, f"\n[{role}]\n{content}\n")
        self.output.see(self._tk.END)

    def _on_send(self, _event: Any) -> None:
        self._send()

    def _send(self) -> None:
        text = self.input.get().strip()
        if not text:
            return
        self.input.delete(0, self._tk.END)
        self._append("You", text)
        answer = self.ide.ask(text)
        self._append("Assistant", answer)

    def _reset(self) -> None:
        self.ide.reset()
        self._append("System", "Conversation reset.")

    def _load_tool_file(self) -> None:
        selected = self._filedialog.askopenfilename(
            title="Load tool JSON file",
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")],
        )
        if not selected:
            return
        try:
            loaded = IDETools.load_custom_tools(Path(selected))
            self.ide.tools.custom_tools.update(loaded)
            self.ide.system_prompt = build_system_prompt(self.ide.tools)
            self.ide.reset()
            self._append("System", f"Loaded {len(loaded)} tools from {selected}. Prompt reset.")
        except Exception as exc:  # noqa: BLE001
            self._append("System", f"Failed to load tools: {exc}")


class KivyIDEGui:
    def __init__(self, ide: AgenticCLIIDE) -> None:
        self.ide = ide

    def run(self) -> None:
        from kivy.app import App
        from kivy.lang import Builder
        from kivy.properties import StringProperty
        from kivy.uix.boxlayout import BoxLayout

        kv = '''
BoxLayout:
    orientation: 'vertical'
    spacing: dp(8)
    padding: dp(8)
    TextInput:
        id: output
        text: root.output_text
        readonly: True
        multiline: True
        size_hint_y: 0.8
    TextInput:
        id: prompt
        hint_text: 'Type prompt...'
        multiline: False
        on_text_validate: root.send_prompt()
        size_hint_y: None
        height: dp(40)
    BoxLayout:
        size_hint_y: None
        height: dp(40)
        spacing: dp(8)
        Button:
            text: 'Send'
            on_release: root.send_prompt()
        Button:
            text: 'Reset'
            on_release: root.reset_chat()
    BoxLayout:
        size_hint_y: None
        height: dp(40)
        spacing: dp(8)
        TextInput:
            id: tool_path
            hint_text: '/sdcard/Download/tools.json'
            multiline: False
        Button:
            text: 'Load Tool File'
            on_release: root.load_tool_file(tool_path.text)
'''

        class Root(BoxLayout):
            output_text = StringProperty("[System]\nAndroid GUI mode ready.\n")

            def _append(self, role: str, content: str) -> None:
                self.output_text += f"\n[{role}]\n{content}\n"

            def send_prompt(self) -> None:
                prompt = self.ids.prompt.text.strip()
                if not prompt:
                    return
                self.ids.prompt.text = ""
                self._append("You", prompt)
                reply = self.parent_gui.ide.ask(prompt)
                self._append("Assistant", reply)

            def reset_chat(self) -> None:
                self.parent_gui.ide.reset()
                self._append("System", "Conversation reset.")

            def load_tool_file(self, raw_path: str) -> None:
                if not raw_path:
                    self._append("System", "Enter a tool JSON path first.")
                    return
                try:
                    loaded = IDETools.load_custom_tools(Path(raw_path).expanduser())
                    self.parent_gui.ide.tools.custom_tools.update(loaded)
                    self.parent_gui.ide.system_prompt = build_system_prompt(self.parent_gui.ide.tools)
                    self.parent_gui.ide.reset()
                    self._append("System", f"Loaded {len(loaded)} tools from {raw_path}.")
                except Exception as exc:  # noqa: BLE001
                    self._append("System", f"Failed to load tools: {exc}")

        class KivyApp(App):
            def build(self) -> Any:
                root = Builder.load_string(kv)
                root.parent_gui = self_gui
                return root

        self_gui = self
        KivyApp().run()


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Agentic IDE using local GGUF model")
    p.add_argument("--model", required=True, help="Path to local .gguf model")
    p.add_argument("--project", default=".", help="Project root directory")
    p.add_argument("--ctx-size", type=int, default=4096, help="Context size")
    p.add_argument("--threads", type=int, default=max(1, (os.cpu_count() or 4) - 1), help="CPU threads")
    p.add_argument("--gpu-layers", type=int, default=0, help="GPU layers for offload")
    p.add_argument("--tools-file", help="Path to JSON file of direct local tools")
    p.add_argument("--sandboxed", action="store_true", help="Restrict file access to project root")
    p.add_argument("--gui", action="store_true", help="Run Tkinter GUI instead of terminal REPL")
    p.add_argument(
        "--gui-backend",
        choices=["auto", "tk", "kivy"],
        default="auto",
        help="GUI backend. Use kivy for Android/APK builds.",
    )
    return p


def load_model(args: argparse.Namespace) -> Any:
    from llama_cpp import Llama

    return Llama(
        model_path=str(args.model),
        n_ctx=args.ctx_size,
        n_threads=args.threads,
        n_gpu_layers=args.gpu_layers,
        verbose=False,
    )


def run_cli(ide: AgenticCLIIDE) -> int:
    print("Agentic CLI IDE ready. Type /help for commands.")
    while True:
        try:
            user_in = input("\nide> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nExiting.")
            break

        if not user_in:
            continue
        if user_in == "/exit":
            break
        if user_in == "/help":
            print("/help, /reset, /tools on|off, /exit")
            continue
        if user_in == "/reset":
            ide.reset()
            print("Conversation reset.")
            continue
        if user_in.startswith("/tools "):
            flag = user_in.split(maxsplit=1)[1].strip().lower()
            ide.tools_enabled = flag == "on"
            print(f"Tools {'enabled' if ide.tools_enabled else 'disabled'}.")
            continue

        print(f"\n{ide.ask(user_in)}")
    return 0


def run_gui(ide: AgenticCLIIDE, backend: str) -> int:
    if backend in {"auto", "tk"}:
        try:
            import tkinter as tk

            root = tk.Tk()
            TkIDEGui(ide, root)
            root.mainloop()
            return 0
        except Exception as exc:  # noqa: BLE001
            if backend == "tk":
                print(f"Tk GUI failed: {exc}", file=sys.stderr)
                return 1
            print(f"Tk GUI unavailable ({exc}), trying Kivy...", file=sys.stderr)

    try:
        KivyIDEGui(ide).run()
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"Kivy GUI failed: {exc}", file=sys.stderr)
        return 1


def main() -> int:
    args = build_parser().parse_args()

    model_path = Path(args.model).expanduser().resolve()
    if not model_path.exists():
        print(f"Model not found: {model_path}", file=sys.stderr)
        return 1
    args.model = model_path

    project_root = Path(args.project).expanduser().resolve()
    if not project_root.exists() or not project_root.is_dir():
        print(f"Invalid project directory: {project_root}", file=sys.stderr)
        return 1

    custom_tools: dict[str, CustomTool] = {}
    if args.tools_file:
        tools_file = Path(args.tools_file).expanduser().resolve()
        if not tools_file.exists():
            print(f"Tools file not found: {tools_file}", file=sys.stderr)
            return 1
        custom_tools = IDETools.load_custom_tools(tools_file)

    print("Loading local GGUF model...", flush=True)
    llm = load_model(args)

    tools = IDETools(project_root=project_root, sandboxed=args.sandboxed, custom_tools=custom_tools)
    ide = AgenticCLIIDE(model=llm, tools=tools)

    if args.gui:
        return run_gui(ide, args.gui_backend)

    return run_cli(ide)


if __name__ == "__main__":
    raise SystemExit(main())
