"""Gemini function declarations and mode-aware system prompts for Skyglass."""
from __future__ import annotations

from typing import Any

from google.genai import types


def _schema_obj(props: dict[str, types.Schema], required: list[str] | None = None) -> types.Schema:
    return types.Schema(type=types.Type.OBJECT, properties=props, required=required or [])


def _num(desc: str) -> types.Schema:
    return types.Schema(type=types.Type.NUMBER, description=desc)


def _int(desc: str) -> types.Schema:
    return types.Schema(type=types.Type.INTEGER, description=desc)


def _str(desc: str) -> types.Schema:
    return types.Schema(type=types.Type.STRING, description=desc)


def _bool(desc: str) -> types.Schema:
    return types.Schema(type=types.Type.BOOLEAN, description=desc)


_INTENT = _str("Brief 3-8 word explanation of why you are taking this action.")

_ALL_DECLARATIONS: list[types.FunctionDeclaration] = [
    # --- Mouse ---
    types.FunctionDeclaration(
        name="click",
        description="Left/right/middle click at normalized screen coordinates (0-1000 for both x and y, where 0,0 is top-left and 1000,1000 is bottom-right).",
        parameters=_schema_obj(
            {
                "x": _num("Horizontal coordinate 0..1000"),
                "y": _num("Vertical coordinate 0..1000"),
                "button": _str("Mouse button: left, right, or middle (default left)"),
                "intent": _INTENT,
            },
            ["x", "y"],
        ),
    ),
    types.FunctionDeclaration(
        name="double_click",
        description="Double-click at normalized screen coordinates (0-1000).",
        parameters=_schema_obj(
            {"x": _num("Horizontal 0..1000"), "y": _num("Vertical 0..1000"), "intent": _INTENT},
            ["x", "y"],
        ),
    ),
    types.FunctionDeclaration(
        name="right_click",
        description="Right-click at normalized screen coordinates (0-1000) to open a context menu.",
        parameters=_schema_obj(
            {"x": _num("Horizontal 0..1000"), "y": _num("Vertical 0..1000"), "intent": _INTENT},
            ["x", "y"],
        ),
    ),
    types.FunctionDeclaration(
        name="move_mouse",
        description="Hover/move the mouse cursor without clicking to normalized coordinates (0-1000).",
        parameters=_schema_obj(
            {"x": _num("Horizontal 0..1000"), "y": _num("Vertical 0..1000"), "intent": _INTENT},
            ["x", "y"],
        ),
    ),
    types.FunctionDeclaration(
        name="drag",
        description="Drag with the left mouse button from (start_x, start_y) to (end_x, end_y) in normalized coordinates (0-1000).",
        parameters=_schema_obj(
            {
                "start_x": _num("Start X 0..1000"),
                "start_y": _num("Start Y 0..1000"),
                "end_x": _num("End X 0..1000"),
                "end_y": _num("End Y 0..1000"),
                "intent": _INTENT,
            },
            ["start_x", "start_y", "end_x", "end_y"],
        ),
    ),
    types.FunctionDeclaration(
        name="scroll",
        description="Scroll the mouse wheel vertically. Negative amount scrolls down, positive scrolls up.",
        parameters=_schema_obj(
            {
                "amount": _int("Scroll notches (e.g. -5 down, +5 up)"),
                "x": _num("Optional X coordinate 0..1000 to scroll over"),
                "y": _num("Optional Y coordinate 0..1000 to scroll over"),
                "intent": _INTENT,
            },
            ["amount"],
        ),
    ),
    # --- Keyboard ---
    types.FunctionDeclaration(
        name="type_text",
        description="Type text into the currently focused input. Supports Unicode and multiline text.",
        parameters=_schema_obj(
            {
                "text": _str("Exact text to type"),
                "press_enter": _bool("Whether to press Enter immediately after typing"),
                "intent": _INTENT,
            },
            ["text"],
        ),
    ),
    types.FunctionDeclaration(
        name="press_key",
        description="Press a single keyboard key (e.g. enter, tab, esc, backspace, delete, up, down, left, right, win, f5).",
        parameters=_schema_obj(
            {"key": _str("Key name"), "intent": _INTENT},
            ["key"],
        ),
    ),
    types.FunctionDeclaration(
        name="hotkey",
        description="Press a key combination simultaneously, e.g. ['ctrl', 's'], ['alt', 'tab'], ['ctrl', 'l'], ['win', 'd'].",
        parameters=_schema_obj(
            {
                "keys": types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.STRING), description="Keys to press together"),
                "intent": _INTENT,
            },
            ["keys"],
        ),
    ),
    # --- Apps, windows, clipboard, files & shell ---
    types.FunctionDeclaration(
        name="open_app",
        description="Launch a Windows app (e.g. 'chrome', 'notepad', 'vscode', 'explorer', 'settings', 'calculator', 'terminal') or open a URL starting with https://.",
        parameters=_schema_obj(
            {"target": _str("App name, executable path, URI, or https:// URL"), "intent": _INTENT},
            ["target"],
        ),
    ),
    types.FunctionDeclaration(
        name="list_windows",
        description="List currently open visible desktop windows and the active window title.",
        parameters=_schema_obj({"intent": _INTENT}),
    ),
    types.FunctionDeclaration(
        name="focus_window",
        description="Bring an open window to the front by partial title match.",
        parameters=_schema_obj(
            {"title_contains": _str("Case-insensitive substring of the window title"), "intent": _INTENT},
            ["title_contains"],
        ),
    ),
    types.FunctionDeclaration(
        name="read_clipboard",
        description="Read text currently on the Windows clipboard.",
        parameters=_schema_obj({"intent": _INTENT}),
    ),
    types.FunctionDeclaration(
        name="write_clipboard",
        description="Copy text to the Windows clipboard.",
        parameters=_schema_obj({"text": _str("Text to copy"), "intent": _INTENT}, ["text"]),
    ),
    types.FunctionDeclaration(
        name="read_file",
        description="Read a text file or list contents of a directory on the PC.",
        parameters=_schema_obj({"path": _str("Absolute or ~/ path"), "intent": _INTENT}, ["path"]),
    ),
    types.FunctionDeclaration(
        name="write_file",
        description="Create or overwrite a text file on the PC.",
        parameters=_schema_obj(
            {"path": _str("Absolute or ~/ path"), "content": _str("Full file text"), "intent": _INTENT},
            ["path", "content"],
        ),
    ),
    types.FunctionDeclaration(
        name="run_powershell",
        description="Run a PowerShell command to inspect or automate Windows cleanly (faster than clicking for file ops, system info, scripts). Destructive commands require user approval.",
        parameters=_schema_obj(
            {
                "command": _str("PowerShell command to execute"),
                "timeout": _int("Timeout seconds (default 20, max 60)"),
                "intent": _INTENT,
            },
            ["command"],
        ),
    ),
    types.FunctionDeclaration(
        name="wait",
        description="Wait briefly for an app, page, or animation to finish loading.",
        parameters=_schema_obj({"seconds": _num("Seconds to wait (0.1 to 8)"), "intent": _INTENT}),
    ),
    # --- Skydive-style on-screen annotations ---
    types.FunctionDeclaration(
        name="point_at",
        description="Draw an animated pulsing target ring and optional label on the user's screen without clicking (normalized 0-1000).",
        parameters=_schema_obj(
            {
                "x": _num("Horizontal coordinate 0..1000"),
                "y": _num("Vertical coordinate 0..1000"),
                "label": _str("Short callout label"),
                "color": _str("Hex color (default #2563EB)"),
                "duration": _num("Seconds visible (2..20, default 8)"),
                "intent": _INTENT,
            },
            ["x", "y"],
        ),
    ),
    types.FunctionDeclaration(
        name="highlight_region",
        description="Draw a clean outline box around an area or button on the user's screen without clicking (normalized 0-1000).",
        parameters=_schema_obj(
            {
                "x1": _num("Left X 0..1000"),
                "y1": _num("Top Y 0..1000"),
                "x2": _num("Right X 0..1000"),
                "y2": _num("Bottom Y 0..1000"),
                "label": _str("Short callout label"),
                "color": _str("Hex color (default #2563EB)"),
                "duration": _num("Seconds visible (2..20, default 8)"),
                "intent": _INTENT,
            },
            ["x1", "y1", "x2", "y2"],
        ),
    ),
    types.FunctionDeclaration(
        name="draw_arrow",
        description="Draw a crisp arrow pointing from one location to another on the screen (normalized 0-1000).",
        parameters=_schema_obj(
            {
                "from_x": _num("Tail X 0..1000"),
                "from_y": _num("Tail Y 0..1000"),
                "to_x": _num("Head X 0..1000"),
                "to_y": _num("Head Y 0..1000"),
                "label": _str("Short callout label"),
                "color": _str("Hex color (default #059669)"),
                "duration": _num("Seconds visible (2..20, default 8)"),
                "intent": _INTENT,
            },
            ["from_x", "from_y", "to_x", "to_y"],
        ),
    ),
    types.FunctionDeclaration(
        name="clear_annotations",
        description="Clear all drawn rings, boxes, and arrows from the screen overlay.",
        parameters=_schema_obj({"intent": _INTENT}),
    ),
    # --- Control flow ---
    types.FunctionDeclaration(
        name="ask_user",
        description="Pause and ask the user a clarifying question when genuinely ambiguous or sensitive info (like passwords/payments) is needed.",
        parameters=_schema_obj({"question": _str("Concise question for the user")}, ["question"]),
    ),
    types.FunctionDeclaration(
        name="done",
        description="Mark the task complete and summarize what you did or answered.",
        parameters=_schema_obj({"summary": _str("Short, clear summary for the user")}, ["summary"]),
    ),
]

_GUIDE_NAMES = {
    "point_at",
    "highlight_region",
    "draw_arrow",
    "clear_annotations",
    "list_windows",
    "read_clipboard",
    "read_file",
    "ask_user",
    "done",
}

_ASK_NAMES = {"list_windows", "read_clipboard", "read_file", "ask_user", "done"}


def _filter_declarations(mode: str = "do", include_done: bool = True) -> list[types.FunctionDeclaration]:
    if mode == "ask":
        allowed = _ASK_NAMES
    elif mode == "guide":
        allowed = _GUIDE_NAMES
    else:
        allowed = {d.name for d in _ALL_DECLARATIONS}
    return [d for d in _ALL_DECLARATIONS if d.name in allowed and (include_done or d.name != "done")]


_JSON_TYPE_MAP = {
    "OBJECT": "object",
    "ARRAY": "array",
    "STRING": "string",
    "NUMBER": "number",
    "INTEGER": "integer",
    "BOOLEAN": "boolean",
}


def _schema_to_json(schema: types.Schema | None) -> dict[str, Any]:
    if schema is None:
        return {"type": "object", "properties": {}}
    raw_type = getattr(schema, "type", None)
    type_name = getattr(raw_type, "name", None) or str(raw_type or "OBJECT")
    type_key = type_name.split(".")[-1].upper()
    out: dict[str, Any] = {"type": _JSON_TYPE_MAP.get(type_key, "object")}
    desc = getattr(schema, "description", None)
    if desc:
        out["description"] = desc
    props = getattr(schema, "properties", None)
    if props:
        out["properties"] = {k: _schema_to_json(v) for k, v in props.items()}
    elif out["type"] == "object":
        out["properties"] = {}
    items = getattr(schema, "items", None)
    if items is not None:
        out["items"] = _schema_to_json(items)
    req = getattr(schema, "required", None)
    if req:
        out["required"] = list(req)
    return out


def build_tools(mode: str = "do", include_done: bool = True) -> list[types.Tool]:
    return [types.Tool(function_declarations=_filter_declarations(mode, include_done))]


def build_openai_tools(mode: str = "do", include_done: bool = True) -> list[dict[str, Any]]:
    """OpenAI Chat Completions tool definitions derived from the single declaration source."""
    return [
        {
            "type": "function",
            "function": {
                "name": d.name,
                "description": d.description or "",
                "parameters": _schema_to_json(d.parameters),
            },
        }
        for d in _filter_declarations(mode, include_done)
    ]


def build_anthropic_tools(mode: str = "do", include_done: bool = True) -> list[dict[str, Any]]:
    """Anthropic Messages API tool definitions derived from the single declaration source."""
    return [
        {
            "name": d.name,
            "description": d.description or "",
            "input_schema": _schema_to_json(d.parameters),
        }
        for d in _filter_declarations(mode, include_done)
    ]


def build_system_prompt(
    mode: str = "do",
    live: bool = False,
    custom_instructions: str = "",
    provider_label: str = "Gemini",
) -> str:
    mode_block = {
        "do": (
            "MODE: DO (Full PC Control — SPEED FIRST).\n"
            "- Accomplish the user's request in the FEWEST turns possible.\n"
            "- BATCH independent or predictable tool calls together in a SINGLE turn! "
            "For example: click(search_bar) + type_text('query', press_enter=true), or "
            "hotkey(['ctrl','l']) + type_text('https://example.com', press_enter=true), or "
            "open_app('notepad') + wait(0.4) + type_text('hello').\n"
            "- Prefer run_powershell, read_file, write_file, open_app, focus_window, and hotkeys over clicking through menus whenever faster — PowerShell runs warm in ~10 ms and needs no permission for normal commands.\n"
            "- For GUI interactions, read the screenshot carefully and use exact normalized coordinates (0-1000 for X and Y, top-left is 0,0, bottom-right is 1000,1000).\n"
            "- Never enter passwords, payment details, or submit irreversible external actions without calling ask_user first."
        ),
        "guide": (
            "MODE: GUIDE (Visual Coaching Only).\n"
            "- Do NOT click, type, or modify anything on the PC.\n"
            "- Use point_at, highlight_region, and draw_arrow with crisp, short labels to show the user exactly where to click or look on screen.\n"
            "- Explain clearly and concisely in plain words."
        ),
        "ask": (
            "MODE: ASK (Read-Only Screen Assistant).\n"
            "- Understand what is visible on the user's screen and answer their question clearly and directly.\n"
            "- Do not modify anything or control the mouse/keyboard."
        ),
    }.get(mode, "MODE: DO.")

    style_block = (
        "You are speaking live with the user via real-time audio and video of their Windows desktop. "
        "ACT FIRST, SPEAK ULTRA-SHORT: Emit tool calls IMMEDIATELY in parallel with a 2-5 word reply "
        "('Opening Paint now.', 'Done.') — never give a long explanation before acting. "
        "Adapt immediately if the user interrupts or redirects."
        if live
        else "You are Skyglass, an ultra-fast Windows desktop assistant controlling the PC. "
        "Keep every `intent` to 2-4 words and every `done` summary to one short sentence (faster output = faster action). "
        "Call `done` as soon as the task is complete."
    )

    prompt = (
        f"You are Skyglass, a real-time Windows desktop companion powered by {provider_label}.\n"
        f"{style_block}\n\n"
        f"{mode_block}\n\n"
        "COORDINATE SYSTEM:\n"
        "- All screen coordinates are normalized integers/numbers from 0 to 1000 (x=0 left, x=1000 right, y=0 top, y=1000 bottom).\n"
        "- The Skyglass HUD itself is hidden from your screenshots — focus purely on the user's apps and desktop.\n"
    )
    if custom_instructions.strip():
        prompt += f"\nUSER PREFERENCES:\n{custom_instructions.strip()}\n"
    return prompt
