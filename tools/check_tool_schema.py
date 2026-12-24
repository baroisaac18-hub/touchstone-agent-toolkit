#!/usr/bin/env python3
"""Validate an OpenAI-style tool definition file.

Expected input: a JSON array of tool objects, or {"tools": [...]}, each shaped like

    {"type": "function",
     "function": {"name": "observe_screen",
                  "description": "...",
                  "parameters": {"type": "object", "properties": {...}, "required": [...]}}}

Checks that catch real breakage:
  * name matches ^[A-Za-z0-9_-]{1,64}$, unique in the file
  * description present, 10..1024 chars, single purpose
  * parameters is a JSON Schema object with type=object and a properties map
  * required entries all exist in properties
  * every property has a type
  * tool name split on '_', '-', '.' and camelCase contains no shell/execution token
    (bash, sh, shell, exec, execute, powershell, eval, sudo, su, system) unless --allow-dangerous;
    read-only informational `system_*` names such as `system_info` are allowed

Exit codes: 0 valid, 1 invalid, 2 usage error.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
CAMEL_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z]|\d|$)|[A-Z]?[a-z]+|\d+")
ALWAYS_DANGEROUS = {"bash", "sh", "shell", "exec", "execute", "powershell", "eval", "sudo", "su"}
SYSTEM_READONLY_MODIFIERS = {
    "info", "status", "stats", "metrics", "version", "health",
    "time", "uptime", "details", "spec", "specs", "summary",
}


def split_name_tokens(name: str) -> list[str]:
    tokens: list[str] = []
    for part in re.split(r"[_\-.]+", name):
        if not part:
            continue
        sub = CAMEL_RE.findall(part)
        tokens.extend(t.lower() for t in (sub if sub else [part]))
    return tokens


def dangerous_token(name: str) -> str | None:
    tokens = split_name_tokens(name)
    for tok in tokens:
        if tok in ALWAYS_DANGEROUS:
            return tok
    if "system" in tokens:
        others = [t for t in tokens if t != "system"]
        if not others or not all(t in SYSTEM_READONLY_MODIFIERS for t in others):
            return "system"
    return None


def load(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("tools", [])
    if not isinstance(data, list):
        raise ValueError("top level must be a list or {\"tools\": [...]}")
    return data


def check_tool(tool: dict, index: int, allow_dangerous: bool) -> list[str]:
    problems: list[str] = []
    where = f"tool[{index}]"

    if not isinstance(tool, dict):
        return [f"{where} is not an object"]
    if tool.get("type") != "function":
        problems.append(f"{where}: type must be 'function'")

    fn = tool.get("function")
    if not isinstance(fn, dict):
        return problems + [f"{where}: missing 'function' object"]

    name = fn.get("name", "")
    where = f"tool '{name or index}'"
    if not isinstance(name, str) or not name:
        problems.append(f"{where}: missing name")
    else:
        if not NAME_RE.match(name):
            problems.append(f"{where}: name must match {NAME_RE.pattern}")
        if not allow_dangerous:
            hit = dangerous_token(name)
            if hit is not None:
                problems.append(
                    f"{where}: contains dangerous token '{hit}'; pass --allow-dangerous to accept"
                )

    desc = fn.get("description", "")
    if not isinstance(desc, str) or len(desc) < 10:
        problems.append(f"{where}: description missing or shorter than 10 chars")
    elif len(desc) > 1024:
        problems.append(f"{where}: description is {len(desc)} chars, limit 1024")

    params = fn.get("parameters")
    if not isinstance(params, dict):
        problems.append(f"{where}: parameters must be an object")
        return problems
    if params.get("type") != "object":
        problems.append(f"{where}: parameters.type must be 'object'")

    props = params.get("properties", {})
    if not isinstance(props, dict):
        problems.append(f"{where}: parameters.properties must be an object")
        props = {}

    required = params.get("required", [])
    if not isinstance(required, list):
        problems.append(f"{where}: parameters.required must be a list")
        required = []
    for r in required:
        if r not in props:
            problems.append(f"{where}: required argument '{r}' is not declared in properties")

    for pname, spec in props.items():
        if not isinstance(spec, dict):
            problems.append(f"{where}: property '{pname}' is not an object")
        elif "type" not in spec:
            problems.append(f"{where}: property '{pname}' has no type")

    return problems


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Validate OpenAI-style tool definitions.")
    ap.add_argument("path", help="JSON file with tool definitions")
    ap.add_argument("--allow-dangerous", action="store_true", help="accept shell-like tool names")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    path = Path(args.path)
    if not path.is_file():
        print(f"no such file: {path}", file=sys.stderr)
        return 2

    try:
        tools = load(path)
    except Exception as exc:  # noqa: BLE001
        print(f"unreadable JSON: {exc}", file=sys.stderr)
        return 2

    problems: list[str] = []
    seen: set[str] = set()
    for i, tool in enumerate(tools):
        problems.extend(check_tool(tool, i, args.allow_dangerous))
        if isinstance(tool, dict) and isinstance(tool.get("function"), dict):
            name = tool["function"].get("name")
            if isinstance(name, str) and name:
                if name in seen:
                    problems.append(f"duplicate tool name '{name}'")
                seen.add(name)

    if args.json:
        print(json.dumps({"tools": len(tools), "problems": problems}, indent=2))
    else:
        for p in problems:
            print("FAIL", p)
        print(f"\ntools={len(tools)} problems={len(problems)}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
