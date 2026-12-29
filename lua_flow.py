from __future__ import annotations

import argparse
import ast
import hashlib
import html
import http.server
import json
import os
import re
import subprocess
import sys
import threading
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from workbench import enhance_workspace

CONTROL_WORDS = {"if", "then", "elseif", "else", "end", "while", "do", "for", "repeat", "until", "function", "local"}
CALL_EXCLUDE = {"if", "elseif", "while", "for", "function", "return", "type", "assert", "not", "and", "or"}
MAX_EVENT_STATEMENTS = 64

@dataclass
class Statement:
    text: str
    src_line: int
    sid: str = ""
    kind: str = "stmt"
    annotations: list[str] = field(default_factory=list)
    calls: list[tuple[str, str]] = field(default_factory=list)  # (symbol, id)
    choice: str = ""


def stable_hex(text: str, prefix: str = "", n: int = 6) -> str:
    h = hashlib.blake2s(text.encode("utf-8"), digest_size=8).hexdigest().upper()
    return f"{prefix}0x{h[:n]}"


LONG_OPEN = re.compile(r"\[(=*)\[")


def strip_line_comment(s: str) -> tuple[str, str]:
    """Split Lua -- comment, respecting quoted strings and long brackets."""
    quote = None
    esc = False
    long_eq = None
    i = 0
    while i < len(s):
        ch = s[i]
        if long_eq is not None:
            close = "]" + "=" * long_eq + "]"
            j = s.find(close, i)
            if j == -1:
                return s, ""
            i = j + len(close)
            long_eq = None
            continue
        if quote:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == quote:
                quote = None
            i += 1
            continue
        if ch in "'\"":
            quote = ch
            i += 1
            continue
        if ch == "[":
            m = LONG_OPEN.match(s,i)
            if m:
                long_eq = len(m.group(1))
                i += len(m.group(0))
                continue
        if s.startswith("--", i):
            return s[:i].rstrip(), s[i:]
        i += 1
    return s.rstrip(), ""


def split_semicolons(line: str) -> list[str]:
    """Split semicolons only at expression nesting depth zero."""
    parts, cur = [], []
    quote = None
    esc = False
    long_eq = None
    depths = {"(": 0, "[": 0, "{": 0}
    pairs = {")": "(", "]": "[", "}": "{"}
    i = 0
    while i < len(line):
        ch = line[i]
        if long_eq is not None:
            close = "]" + "=" * long_eq + "]"
            if line.startswith(close, i):
                cur.extend(close)
                i += len(close)
                long_eq = None
                continue
            cur.append(ch); i += 1; continue
        if quote:
            cur.append(ch)
            if esc: esc = False
            elif ch == "\\": esc = True
            elif ch == quote: quote = None
            i += 1; continue
        if ch in "'\"":
            quote = ch; cur.append(ch); i += 1; continue
        if ch == "[":
            m = LONG_OPEN.match(line,i)
            if m:
                long_eq = len(m.group(1)); cur.extend(m.group(0)); i += len(m.group(0)); continue
        if ch in depths:
            depths[ch] += 1
        elif ch in pairs:
            k = pairs[ch]; depths[k] = max(0, depths[k] - 1)
        if ch == ";" and not any(depths.values()):
            p = "".join(cur).strip()
            if p: parts.append(p)
            cur = []
        else:
            cur.append(ch)
        i += 1
    p = "".join(cur).strip()
    if p: parts.append(p)
    return parts


def split_top_level_commas(text: str) -> list[str]:
    """Split a Lua expression list without cutting nested/string commas."""
    return [part["text"] for part in split_top_level_comma_spans(text)]


def split_top_level_comma_spans(text: str) -> list[dict]:
    """Split a Lua expression list and preserve source spans."""
    parts: list[str] = []
    start = 0
    quote = None
    esc = False
    long_eq = None
    depths = {"(": 0, "[": 0, "{": 0}
    pairs = {")": "(", "]": "[", "}": "{"}
    i = 0
    while i < len(text):
        ch = text[i]
        if long_eq is not None:
            close = "]" + "=" * long_eq + "]"
            if text.startswith(close, i):
                i += len(close)
                long_eq = None
                continue
            i += 1
            continue
        if quote:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == quote:
                quote = None
            i += 1
            continue
        if ch in "'\"":
            quote = ch
            i += 1
            continue
        if ch == "[":
            m = LONG_OPEN.match(text,i)
            if m:
                long_eq = len(m.group(1))
                i += len(m.group(0))
                continue
        if ch in depths:
            depths[ch] += 1
        elif ch in pairs:
            key = pairs[ch]
            depths[key] = max(0, depths[key] - 1)
        elif ch == "," and not any(depths.values()):
            raw = text[start:i]
            part = raw.strip()
            if part:
                left = len(raw) - len(raw.lstrip())
                right = len(raw.rstrip())
                parts.append({"text": part, "start": start + left, "end": start + right})
            start = i + 1
        i += 1
    raw = text[start:]
    tail = raw.strip()
    if tail:
        left = len(raw) - len(raw.lstrip())
        right = len(raw.rstrip())
        parts.append({"text": tail, "start": start + left, "end": start + right})
    return parts


def find_top_level_assignment(text: str) -> int | None:
    """Find plain assignment `=` while excluding comparisons and nesting."""
    quote = None
    esc = False
    long_eq = None
    depth = 0
    i = 0
    while i < len(text):
        ch = text[i]
        if long_eq is not None:
            close = "]" + "=" * long_eq + "]"
            if text.startswith(close, i):
                i += len(close)
                long_eq = None
                continue
            i += 1
            continue
        if quote:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == quote:
                quote = None
            i += 1
            continue
        if ch in "'\"":
            quote = ch
            i += 1
            continue
        if ch == "[":
            m = LONG_OPEN.match(text,i)
            if m:
                long_eq = len(m.group(1))
                i += len(m.group(0))
                continue
        if ch in "({[":
            depth += 1
        elif ch in ")}]":
            depth = max(0, depth - 1)
        elif ch == "=" and depth == 0:
            prev = text[i - 1] if i else ""
            nxt = text[i + 1] if i + 1 < len(text) else ""
            if prev not in "<>=~" and nxt != "=":
                return i
        i += 1
    return None


def extract_value_expressions(text: str, kind: str) -> tuple[str, list[str]] | None:
    """Extract value-list evaluation units for assignments and returns."""
    stripped = text.strip()
    if kind == "terminal" and re.match(r"^return\b", stripped):
        rest = re.sub(r"^return\b", "", stripped, count=1).strip()
        return ("return", split_top_level_commas(rest)) if rest else None
    if kind != "stmt":
        return None
    eq = find_top_level_assignment(stripped)
    if eq is None:
        return None
    rhs = stripped[eq + 1:].strip()
    if not rhs:
        return None
    return "assignment", split_top_level_commas(rhs)


def extract_value_units(text: str, kind: str) -> tuple[str, list[dict]] | None:
    """Return assignment/return value expressions with statement-local spans.

    Lua adjusts every non-final expression in a value list to one result. The
    final expression is the only position that may expand to multiple results.
    Evaluation order between sibling expressions is intentionally not claimed.
    """
    stripped = text.strip()
    leading = len(text) - len(text.lstrip())
    if kind == "terminal" and re.match(r"^return\b", stripped):
        m = re.match(r"^return\b", stripped)
        assert m is not None
        payload_start = leading + m.end()
        while payload_start < len(text) and text[payload_start].isspace():
            payload_start += 1
        if payload_start >= len(text):
            return None
        units = split_top_level_comma_spans(text[payload_start:])
        for unit in units:
            unit["start"] += payload_start
            unit["end"] += payload_start
        return "return", units
    if kind != "stmt":
        return None
    eq = find_top_level_assignment(stripped)
    if eq is None:
        return None
    eq += leading
    payload_start = eq + 1
    while payload_start < len(text) and text[payload_start].isspace():
        payload_start += 1
    if payload_start >= len(text):
        return None
    units = split_top_level_comma_spans(text[payload_start:])
    for unit in units:
        unit["start"] += payload_start
        unit["end"] += payload_start
    return "assignment", units


def split_inline_controls(s: str) -> list[str]:
    """Best-effort split of compact one-line control flow into logical statements."""
    # Protect strings by scanning words outside strings/brackets, then cut at structural keywords.
    cuts = []
    quote = None; esc = False; depth = 0; long_eq = None; i = 0
    word_re = re.compile(r"\b(then|elseif|else|end|do|until)\b")
    while i < len(s):
        ch = s[i]
        if long_eq is not None:
            close = "]" + "=" * long_eq + "]"
            if s.startswith(close, i): i += len(close); long_eq = None; continue
            i += 1; continue
        if quote:
            if esc: esc = False
            elif ch == "\\": esc = True
            elif ch == quote: quote = None
            i += 1; continue
        if ch in "'\"": quote = ch; i += 1; continue
        if ch == "[":
            m = LONG_OPEN.match(s,i)
            if m: long_eq = len(m.group(1)); i += len(m.group(0)); continue
        if ch in "({[": depth += 1
        elif ch in ")}]": depth = max(0, depth - 1)
        if depth == 0:
            m = word_re.match(s, i)
            if m:
                kw = m.group(1)
                # 'then'/'do' stay attached to header; split after them. others split before.
                if kw in ("then", "do"):
                    cuts.append((m.end(), "after"))
                else:
                    cuts.append((m.start(), "before"))
                    if kw in ("else", "end"):
                        cuts.append((m.end(), "after"))
                i = m.end(); continue
        i += 1
    if not cuts: return [s.strip()] if s.strip() else []
    points = sorted(set([0, len(s)] + [p for p, _ in cuts]))
    out = []
    for a, b in zip(points, points[1:]):
        x = s[a:b].strip()
        if x: out.append(x)
    return out


def source_lines(src: str, *, with_balance=False):
    """Remove long comments while preserving line numbers and quoted delimiters."""
    long_open = re.compile(r"\[(=*)\[")
    close = None
    comment = False
    for line in src.splitlines():
        code, notes = [], []
        delta = 0
        pos = 0
        while pos < len(line):
            if close:
                end = line.find(close, pos)
                stop = end+len(close) if end>=0 else len(line)
                (notes if comment else code).append(line[pos:stop])
                pos = stop
                if end>=0:
                    if comment:
                        code.append(" ")
                    close, comment = None, False
                continue
            if line[pos] in "'\"\x60":
                start = pos
                pos += 1
                while pos < len(line):
                    if line[pos] == "\\":
                        pos += 2
                    elif line[pos] == line[start]:
                        pos += 1
                        break
                    else:
                        pos += 1
                code.append(line[start:pos])
                continue
            comment = line.startswith("--",pos)
            opening = long_open.match(line,pos+2 if comment else pos)
            if opening:
                close = "]"+opening[1]+"]"
                (notes if comment else code).append(line[pos:opening.end()])
                pos = opening.end()
            elif comment:
                notes.append(line[pos:])
                comment = False
                break
            else:
                if line[pos] in "({[":
                    delta += 1
                elif line[pos] in ")}]":
                    delta -= 1
                code.append(line[pos])
                pos += 1
        note = " ".join(notes)
        if note and not note.startswith("--"):
            note = "-- " + note
        pair = ("".join(code), note)
        yield (*pair,delta,bool(close and not comment)) if with_balance else pair


def normalize_source(src: str) -> list[Statement]:
    if len(src) >= 4096:
        from luau_syntax import compact_source
        compact = compact_source(src)
        if compact:
            return [Statement(part, line) for part, line in compact]
    out: list[Statement] = []
    pending = []
    pending_line = 1
    balance = 0
    in_long = False
    # Accumulate only the current line's unquoted brackets. Rescanning the
    # entire pending expression is quadratic on multiline wrapper functions.
    for lineno,(code,comment,delta,open_long) in enumerate(source_lines(src,with_balance=True),1):
        stripped = code if in_long else code.lstrip()
        if not open_long:
            stripped = stripped.rstrip()
        if not stripped and not in_long:
            if comment.strip():
                out.append(Statement(comment.strip(),lineno,kind="comment"))
            continue
        if pending:
            pending.append("\n" if in_long else " ")
        else:
            pending_line=lineno
        pending.append(stripped)
        balance+=delta
        in_long=open_long
        # A vararg token terminates an expression. Concatenation and
        # member access still require the following line.
        if balance>0 or in_long or re.search(r"(?:[,+\-*/%^]|\band\b|\bor\b|=|(?<!\.)\.{1,2})$", stripped):
            continue
        for semi in split_semicolons("".join(pending)):
            if re.search(r"(?:=|\breturn)\s*if\b", semi):
                from luau_syntax import choice_parts
                parts = choice_parts(semi)
                if parts:
                    returns = semi.lstrip().startswith("return")
                    for part, role in zip(parts, ("test", "yes", "no")):
                        out.append(Statement(part, pending_line, choice=("return-" if returns else "") + role))
                    continue
            for part in split_inline_controls(semi):
                out.append(Statement(part,pending_line))
        pending.clear()
        balance=0
    if pending:
        out.append(Statement("".join(pending),pending_line))
    return out


def classify(s: str) -> str:
    t = s.strip()
    if t.startswith("--"): return "comment"
    if re.match(r"^::[A-Za-z_]\w*::$", t): return "label"
    if re.match(r"^(local\s+)?function\b", t): return "function"
    if re.match(r"^(?:local\s+)?[A-Za-z_]\w*(?:(?:\.|:)[A-Za-z_]\w*)*\s*=\s*function\s*\(", t): return "function"
    if re.match(r"^if\b.*\bthen\s*$", t, re.S): return "if"
    if re.match(r"^elseif\b.*\bthen\s*$", t, re.S): return "elseif"
    if t == "else": return "else"
    if t == "end": return "end"
    if re.match(r"^while\b.*\bdo\s*$", t, re.S): return "while"
    if re.match(r"^for\b.*\bdo\s*$", t, re.S): return "for"
    if t == "repeat": return "repeat"
    if re.match(r"^until\b", t): return "until"
    if t == "do": return "do"
    if re.match(r"^(?:break|return|goto)\b", t): return "terminal"
    return "stmt"


def extract_label_name(text: str) -> str | None:
    m = re.match(r"^::([A-Za-z_]\w*)::$", text.strip())
    return m.group(1) if m else None


def extract_goto_name(text: str) -> str | None:
    m = re.match(r"^goto\s+([A-Za-z_]\w*)\s*$", text.strip())
    return m.group(1) if m else None


def condition_expr(text: str, kind: str) -> str | None:
    t = text.strip()
    patterns = {
        "if": r"^if\s+(.*?)\s+then$",
        "elseif": r"^elseif\s+(.*?)\s+then$",
        "while": r"^while\s+(.*?)\s+do$",
        "until": r"^until\s+(.*)$",
    }
    pat = patterns.get(kind)
    if not pat:
        return None
    m = re.match(pat, t)
    return m.group(1).strip() if m else None


def split_short_circuit(expr: str) -> tuple[list[str], list[str]]:
    """Split top-level Lua `and`/`or` while preserving strings and nesting."""
    parts: list[str] = []
    ops: list[str] = []
    start = 0
    quote = None
    esc = False
    long_eq = None
    depth = 0
    i = 0
    while i < len(expr):
        ch = expr[i]
        if long_eq is not None:
            close = "]" + "=" * long_eq + "]"
            if expr.startswith(close, i):
                i += len(close); long_eq = None; continue
            i += 1; continue
        if quote:
            if esc: esc = False
            elif ch == "\\": esc = True
            elif ch == quote: quote = None
            i += 1; continue
        if ch in "'\"":
            quote = ch; i += 1; continue
        if ch == "[":
            m = re.match(r"\[(=*)\[", expr[i:])
            if m:
                long_eq = len(m.group(1)); i += len(m.group(0)); continue
        if ch in "({[": depth += 1
        elif ch in ")}]": depth = max(0, depth - 1)
        if depth == 0:
            m = re.match(r"\b(and|or)\b", expr[i:])
            if m:
                part = expr[start:i].strip()
                if part:
                    parts.append(part)
                    ops.append(m.group(1))
                    i += len(m.group(0))
                    start = i
                    continue
        i += 1
    tail = expr[start:].strip()
    if tail:
        parts.append(tail)
    if len(parts) != len(ops) + 1:
        return [expr], []
    return parts, ops


def short_circuit_route(ops: list[str], step: int, true_target: str, false_target: str) -> str:
    """Describe Lua boolean evaluation for a 1-based operand step.

    Lua gives `and` higher precedence than `or`. For an `and` operand that
    becomes false, evaluation skips the rest of that AND-chain and resumes at
    the operand after the next OR, if one exists.
    """
    op_index = step - 1
    if op_index >= len(ops):
        return f"true -> {true_target} | false -> {false_target}"
    op = ops[op_index]
    if op == "or":
        return f"true -> {true_target} | false -> <expr:{step+1}>"
    next_or = next((j for j in range(op_index, len(ops)) if ops[j] == "or"), None)
    false_route = f"<expr:{next_or + 2}>" if next_or is not None else false_target
    return f"true -> <expr:{step+1}> | false -> {false_route}"


def resolve_expr_routes(route: str, step_ids: list[str]) -> str:
    """Replace temporary <expr:N> routes with concrete E anchors."""
    def repl(m: re.Match) -> str:
        step = int(m.group(1))
        if 1 <= step <= len(step_ids):
            return step_ids[step - 1]
        return m.group(0)
    return re.sub(r"<expr:(\d+)>", repl, route)


def extract_function_name(text: str) -> str | None:
    m = re.match(r"^(?:local\s+)?function\s+([A-Za-z_][\w.:]*)\s*\(", text.strip())
    if m:
        return m.group(1)
    m = re.match(
        r"^(?:local\s+)?([A-Za-z_]\w*(?:(?:\.|:)[A-Za-z_]\w*)*)\s*=\s*function\s*\(",
        text.strip(),
    )
    return m.group(1) if m else None


STRING_TOKEN = re.compile(r""""(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\[(=*)\[.*?\]\1\]""", re.S)


def mask_strings(text: str) -> str:
    """Keep offsets stable so calls can still link to the original statement."""
    return STRING_TOKEN.sub(lambda match: " " * len(match[0]), text)


def extract_calls(text: str) -> list[str]:
    if classify(text) == "function":
        # Strip declaration head, but preserve possible weird body not expected after normalization.
        return []
    names = []
    # foo(...), obj.foo(...), obj:foo(...)
    for m in re.finditer(r"(?<![\w])([A-Za-z_]\w*(?:(?:\.|:)[A-Za-z_]\w*)*)\s*\(", mask_strings(text)):
        name = m.group(1)
        if name.split(".")[0].split(":")[0] not in CALL_EXCLUDE:
            names.append(name)
    return list(dict.fromkeys(names))


def extract_call_sites(text: str) -> list[dict]:
    """Return nested call sites with parent/child relationships.

    Duplicate calls are preserved. The structure records only semantic
    dependencies that are safe to claim: a nested child call must complete
    before its containing parent call can be invoked.
    """
    if classify(text) == "function":
        return []

    masked = mask_strings(text)
    by_open = {}
    for match in re.finditer(r"(?<![\w])([A-Za-z_]\w*(?:(?:\.|:)[A-Za-z_]\w*)*)\s*\(", masked):
        name = match.group(1)
        if name.split(".")[0].split(":")[0] not in CALL_EXCLUDE:
            pos = match.end() - 1
            by_open[pos] = dict(name=name, start=match.start(), open=pos,
                                end=len(text)-1, children=[], parent=None)
    if not by_open:
        return []
    # Grouping parentheses change depth but not the nearest enclosing call.
    stack = []
    parent = None
    for token in re.finditer(r"[()]", masked):
        if token[0] == "(":
            site = by_open.get(token.start())
            stack.append(site)
            if site is not None:
                site["parent"] = parent
                if parent is not None:
                    parent["children"].append(site)
                parent = site
        elif stack:
            site = stack.pop()
            if site is not None:
                site["end"] = token.start()
                parent = site["parent"]
    return list(by_open.values())


def match_blocks(stmts: list[Statement]) -> tuple[dict[int, dict], dict[int, int]]:
    """Match structural blocks before statement IDs are assigned."""
    stack: list[dict] = []
    block_meta: dict[int, dict] = {}
    end_to_start: dict[int, int] = {}
    for i, st in enumerate(stmts):
        kind = st.kind
        if kind in ("if", "while", "for", "function", "do", "repeat"):
            stack.append({"kind": kind, "start": i, "arms": [i] if kind == "if" else []})
        elif kind in ("elseif", "else"):
            for frame in reversed(stack):
                if frame["kind"] == "if":
                    frame["arms"].append(i)
                    break
        elif kind == "until":
            repeat_pos = next(
                (p for p in range(len(stack) - 1, -1, -1) if stack[p]["kind"] == "repeat"),
                None,
            )
            if repeat_pos is not None:
                frame = stack.pop(repeat_pos)
                frame["end"] = i
                block_meta[frame["start"]] = frame
                end_to_start[i] = frame["start"]
        elif kind == "end" and stack:
            frame = stack.pop()
            frame["end"] = i
            block_meta[frame["start"]] = frame
            end_to_start[i] = frame["start"]
    return block_meta, end_to_start


def assign_runtime_statement_ids(stmts: list[Statement], block_meta: dict[int, dict], sites_by_index=None) -> None:
    """Assign IDs in deterministic runtime-first visitation order.

    Function declarations execute in their surrounding scope, but their bodies
    do not. A known function body is therefore first visited at its first call;
    bodies that cannot be reached statically are appended in source order so
    every logical statement still receives an anchor. Branch alternatives and
    unspecified sibling evaluations retain source order as a deterministic
    tie-breaker.
    """
    function_starts = {
        name: i
        for i, st in enumerate(stmts)
        if (name := extract_function_name(st.text)) is not None
    }
    order: list[int] = []
    visited: set[int] = set()
    walked_functions: set[int] = set()
    active_functions: set[int] = set()

    def call_names(index: int):
        sites = sites_by_index[index] if sites_by_index is not None else extract_call_sites(stmts[index].text)
        # Sites arrive in preorder. Flush completed subtrees before siblings.
        pending = []
        for site in sites:
            while pending and pending[-1] is not site["parent"]:
                yield pending.pop()["name"]
            pending.append(site)
        while pending:
            yield pending.pop()["name"]

    def walk_function(start: int) -> None:
        if start in walked_functions or start in active_functions or start not in visited:
            return
        frame = block_meta.get(start)
        if not frame or frame["kind"] != "function":
            return
        active_functions.add(start)
        walk_range(start + 1, frame["end"] + 1)
        active_functions.remove(start)
        walked_functions.add(start)

    def visit(i: int) -> None:
        if i in visited or stmts[i].kind == "comment":
            return
        visited.add(i)
        order.append(i)
        for name in call_names(i):
            callee = function_starts.get(name)
            if callee is not None:
                walk_function(callee)

    def walk_range(begin: int, end: int) -> None:
        i = begin
        while i < end:
            st = stmts[i]
            visit(i)
            frame = block_meta.get(i)
            if st.kind == "function" and frame and frame["kind"] == "function":
                i = frame["end"] + 1
            else:
                i += 1

    walk_range(0, len(stmts))

    # Preserve anchors for uncalled functions and structurally unreachable code.
    for start in sorted(function_starts.values()):
        walk_function(start)
    for i, st in enumerate(stmts):
        if st.kind != "comment":
            visit(i)

    for number, i in enumerate(order, 1):
        stmts[i].sid = f"0x{number:06X}"


def annotate(stmts: list[Statement]) -> dict:
    for st in stmts:
        st.kind = ("terminal" if st.choice.startswith("return-") and not st.choice.endswith("test")
                   else "stmt" if st.choice else classify(st.text))

    block_meta, end_to_start = match_blocks(stmts)
    call_sites_by_stmt = {i: extract_call_sites(st.text) for i, st in enumerate(stmts)}
    assign_runtime_statement_ids(stmts, block_meta, call_sites_by_stmt)

    # Function IDs use names so all references agree.
    funcs: dict[str, str] = {}
    for st in stmts:
        name = extract_function_name(st.text)
        if name:
            funcs[name] = stable_hex("function:" + name, "$", 6)

    # Reuse the same call tree for runtime order, symbols and eval anchors.
    for i, st in enumerate(stmts):
        sites = call_sites_by_stmt[i]
        symbols = {}
        for site in sites:
            name = site["name"]
            if name not in symbols:
                symbols[name] = funcs.get(name) or stable_hex("call:" + name, "$", 6)
                st.calls.append((name, symbols[name]))
            site["cid"] = symbols[name]
            site["eid"] = stable_hex(
                f"eval:{st.sid}:{site['start']}:{site['name']}",
                "A",
                6,
            )

    # Helpers
    def next_exec(idx: int) -> int | None:
        j = idx + 1
        while j < len(stmts) and stmts[j].kind == "comment": j += 1
        return j if j < len(stmts) else None

    def target(idx: int | None) -> str:
        return f"@{stmts[idx].sid}" if idx is not None else "<exit>"

    # Find the innermost matched block that contains an index. Used for
    # break/return semantics and function-local flow annotations.
    parents = []
    active = []
    for index in range(len(stmts)):
        while active and block_meta[active[-1]]["end"] < index:
            active.pop()
        parents.append(active[-1] if active else None)
        if index in block_meta:
            active.append(index)

    def enclosing_blocks(idx: int):
        while (idx := parents[idx]) is not None:
            yield idx, block_meta[idx]

    def function_scope(idx: int) -> int | None:
        fr = next(((start, meta) for start, meta in enclosing_blocks(idx) if meta["kind"] == "function"), None)
        if fr:
            return fr[0]
        if idx in block_meta and block_meta[idx]["kind"] == "function":
            return idx
        return None

    labels: dict[tuple[int | None, str], tuple[int, str]] = {}
    for i, st in enumerate(stmts):
        name = extract_label_name(st.text)
        if name:
            lid = stable_hex(f"label:{function_scope(i)}:{name}", "L", 6)
            labels[(function_scope(i), name)] = (i, lid)
            st.annotations.append(f"-- {lid} label {name}")

    # Function definition annotations.
    for i, st in enumerate(stmts):
        name = extract_function_name(st.text)
        if name:
            st.annotations.append(f"-- {funcs[name]} def {name}")

    # Compute continuations from the outside in. A nested block that
    # closes an arm or loop must inherit its true successor, never fall
    # through to the next arm or to a non-executable closing 'end'.
    continuations = {}
    after_block = {}

    def finish_tail(start, boundary, dest, label):
        tail=boundary-1
        while tail>start and stmts[tail].kind=="comment":
            tail-=1
        if tail<=start or stmts[tail].kind=="terminal":
            return
        if tail in end_to_start:
            continuations[tail]=dest
        else:
            stmts[tail].annotations.append(f"-- {label} -> {target(dest)}")

    for start in sorted(block_meta):
        fr=block_meta[start]
        kind = fr["kind"]; end = fr["end"]
        after = continuations[end] if end in continuations else next_exec(end)
        after_block[start]=after
        if kind == "if":
            arms = fr["arms"]
            # each if/elseif condition: true -> first body stmt, false -> next arm or after end
            for pos, arm_i in enumerate(arms):
                arm = stmts[arm_i]
                if arm.kind in ("if", "elseif"):
                    cond_id = stable_hex(f"cond:{arm.sid}", "C", 5)
                    arm.annotations.append(f"-- cond {cond_id}")
                    true_i = next_exec(arm_i)
                    boundary=arms[pos+1] if pos+1<len(arms) else end
                    if true_i==boundary:
                        true_i=after
                    false_i = arms[pos+1] if pos+1 < len(arms) else after
                    true_sid = f"@{stmts[true_i].sid}" if true_i is not None else "<exit>"
                    false_sid = f"@{stmts[false_i].sid}" if false_i is not None else "<exit>"
                    arm.annotations.append(f"-- branch true -> {true_sid} | false -> {false_sid}")
                    expr = condition_expr(arm.text, arm.kind)
                    parts, ops = split_short_circuit(expr) if expr else ([], [])
                    if ops:
                        step_ids = [
                            stable_hex(f"expr:{arm.sid}:{step}:{part}", "E", 5)
                            for step, part in enumerate(parts, 1)
                        ]
                        for step, part in enumerate(parts, 1):
                            eid = step_ids[step - 1]
                            route = resolve_expr_routes(short_circuit_route(ops, step, true_sid, false_sid), step_ids)
                            arm.annotations.append(f"-- cond-step {eid} [{step}] {part} | {route}")
                elif arm.kind == "else":
                    body_i = next_exec(arm_i)
                    if body_i==end:
                        body_i=after
                    arm.annotations.append(f"-- branch -> {target(body_i)}")
            for arm_i,boundary in zip(arms,arms[1:]+[end]):
                finish_tail(arm_i,boundary,after,"next")
        elif kind=="do":
            first=next_exec(start)
            stmts[start].annotations.append(f"-- next -> {target(after if first==end else first)}")
            finish_tail(start,end,after,"next")
        elif kind in ("while", "for"):
            hdr = stmts[start]
            cond_id = stable_hex(f"cond:{hdr.sid}", "C", 5)
            hdr.annotations.append(f"-- cond {cond_id}")
            body = next_exec(start)
            if body==end:
                body=start
            t = f"@{stmts[body].sid}" if body is not None else "<exit>"
            f = f"@{stmts[after].sid}" if after is not None else "<exit>"
            hdr.annotations.append(f"-- branch true -> {t} | false -> {f}")
            expr = condition_expr(hdr.text, hdr.kind)
            parts, ops = split_short_circuit(expr) if expr else ([], [])
            if ops:
                step_ids = [
                    stable_hex(f"expr:{hdr.sid}:{step}:{part}", "E", 5)
                    for step, part in enumerate(parts, 1)
                ]
                for step, part in enumerate(parts, 1):
                    eid = step_ids[step - 1]
                    route = resolve_expr_routes(short_circuit_route(ops, step, t, f), step_ids)
                    hdr.annotations.append(f"-- cond-step {eid} [{step}] {part} | {route}")
            finish_tail(start,end,start,"loop")
        elif kind == "repeat":
            stmts[start].annotations.append(f"-- next -> {target(next_exec(start))}")
            until = stmts[end]
            cond_id = stable_hex(f"cond:{until.sid}", "C", 5)
            until.annotations.append(f"-- cond {cond_id}")
            body = next_exec(start)
            f = f"@{stmts[body].sid}" if body is not None else "<exit>"
            t = f"@{stmts[after].sid}" if after is not None else "<exit>"
            until.annotations.append(f"-- branch true -> {t} | false -> {f}")
            expr = condition_expr(until.text, until.kind)
            parts, ops = split_short_circuit(expr) if expr else ([], [])
            if ops:
                step_ids = [
                    stable_hex(f"expr:{until.sid}:{step}:{part}", "E", 5)
                    for step, part in enumerate(parts, 1)
                ]
                for step, part in enumerate(parts, 1):
                    eid = step_ids[step - 1]
                    route = resolve_expr_routes(short_circuit_route(ops, step, t, f), step_ids)
                    until.annotations.append(f"-- cond-step {eid} [{step}] {part} | {route}")

        elif kind == "function":
            # Defining a function does not execute its body. At load/runtime the
            # closure is created and control continues after the matching end.
            # Calls still jump to this statement's $ anchor for navigation.
            hdr = stmts[start]
            hdr.annotations.append(f"-- next -> {target(after)}")

    # Terminal control flow. These annotations intentionally describe runtime
    # semantics instead of merely pointing at the next source line.
    for i, st in enumerate(stmts):
        if st.kind != "terminal":
            continue
        text = st.text.strip()
        if text == "break":
            loop = next(
                ((start, fr) for start, fr in enclosing_blocks(i) if fr["kind"] in ("while", "for", "repeat")),
                None,
            )
            after = after_block[loop[0]] if loop else None
            st.annotations.append(f"-- break -> {target(after)}")
        elif text.startswith("return"):
            st.annotations.append("-- return -> <caller>")
        elif text.startswith("goto"):
            name = extract_goto_name(text)
            resolved = labels.get((function_scope(i), name)) if name else None
            if resolved:
                label_i, lid = resolved
                st.annotations.append(f"-- goto {lid} {name} -> @{stmts[label_i].sid}")
            else:
                st.annotations.append(f"-- goto {name or '?'} -> <label:unresolved>")

    # A function that reaches its closing `end` performs an implicit return.
    # The same `end` is skipped when the function is merely being defined;
    # that source-load edge is represented on the function header above.
    for end, start in end_to_start.items():
        if block_meta[start]["kind"] == "function":
            stmts[end].annotations.append("-- return -> <caller>")

    # Both expression arms flow to the same continuation (or return).
    # The final arm may already carry the enclosing block's exit edge.
    for i, st in enumerate(stmts):
        if not st.choice.endswith("test"):
            continue
        st.annotations.append(f"-- branch true -> {target(i+1)} | false -> {target(i+2)}")
        if st.choice == "test":
            exits = [a for a in stmts[i+2].annotations if a.startswith(("-- branch", "-- next", "-- loop"))]
            stmts[i+1].annotations.extend(exits or [f"-- next -> {target(next_exec(i+2))}"])

    # Sequential path for ordinary statements. This makes the text itself a walkable CFG.
    for i, st in enumerate(stmts):
        if st.kind == "comment":
            continue
        has_flow = any(a.startswith(("-- branch", "-- next", "-- loop")) for a in st.annotations)
        if st.kind in ("stmt", "label") and not has_flow:
            nxt = next_exec(i)
            if nxt is not None:
                st.annotations.append(f"-- next -> @{stmts[nxt].sid}")

    def call_continuation(st: Statement, idx: int) -> str:
        """Return the control-flow destination after a call on this statement.

        A source-order next line is wrong at branch tails and loop tails, so
        prefer the CFG edge already attached to the statement. Calls embedded
        in a condition resume inside that same logical statement before the
        branch is chosen.
        """
        if st.kind in ("if", "elseif", "while", "for", "until"):
            return f"<resume:@{st.sid}>"
        if st.kind == "terminal":
            if st.text.strip().startswith("return"):
                return "<caller>"
            if st.text.strip() == "break":
                edge = next((a for a in st.annotations if a.startswith("-- break -> ")), None)
                return edge[len("-- break -> "):] if edge else "<exit>"
        for prefix in ("-- next -> ", "-- loop -> "):
            edge = next((a for a in st.annotations if a.startswith(prefix)), None)
            if edge:
                return edge[len(prefix):]
        return target(next_exec(idx))

    callee_statements = {
        name: st
        for st in stmts
        if (name := extract_function_name(st.text)) is not None
    }

    def callee_target(name: str) -> str:
        callee_stmt = callee_statements.get(name)
        return f"@{callee_stmt.sid}" if callee_stmt is not None else "<external>"

    # Nested calls are dependencies, but sibling argument evaluation order is
    # deliberately not invented. Lua does not provide a portable left-to-right
    # guarantee for function-call argument expressions.
    for i, st in enumerate(stmts):
        sites = call_sites_by_stmt[i]
        for site in sites:
            children = site["children"]
            if children:
                deps = ", ".join(f"{child['eid']}:{child['name']}" for child in children)
                sibling_order = "unspecified" if len(children) > 1 else "source"
                st.annotations.append(
                    f"-- eval {site['eid']} {site['name']} waits <- [{deps}] | sibling-order:{sibling_order}"
                )
            else:
                st.annotations.append(f"-- eval {site['eid']} {site['name']} ready")

            parent = site.get("parent")
            continuation = f"<eval:{parent['eid']}>" if parent is not None else call_continuation(st, i)
            st.annotations.append(
                f"-- {site['cid']} eval-call {site['eid']} {site['name']} -> {callee_target(site['name'])}"
                f" | return -> {continuation}"
            )

    for i, st in enumerate(stmts):
        for name, cid in st.calls:
            continuation = call_continuation(st, i)
            st.annotations.append(f"-- {cid} call {name} -> {callee_target(name)} | return -> {continuation}")

    return {
        "functions": funcs,
        "blocks": block_meta,
        "end_to_start": end_to_start,
        "labels": labels,
        "call_sites": call_sites_by_stmt,
    }


def render_lua(stmts: list[Statement]) -> str:
    lines = [
        "-- Generated by luare",
        "-- @0x...... statement; $0x...... callable; C0x... condition; E0x... condition-step; A0x... call-eval; L0x... label",
        "",
    ]
    indent = 0
    for st in stmts:
        if st.kind in ("end", "else", "elseif", "until"):
            indent = max(0, indent - 1)
        pref = "    " * indent
        if st.kind == "comment":
            lines.append(pref + st.text)
            continue
        lines.append(pref + f"-- @{st.sid} [src:{st.src_line}]")
        for ann in st.annotations:
            lines.append(pref + ann)
        lines.append(pref + st.text)
        if st.kind in ("if", "elseif", "else", "while", "for", "function", "do", "repeat"):
            indent += 1
    return "\n".join(lines) + "\n"


def anchorize_comment(text: str) -> str:
    esc = html.escape(text)
    esc = re.sub(r"@(?P<id>0x[0-9A-Fa-f]+)", lambda m: f'<a href="#stmt-{m.group("id")}" class="jump jump-statement">@{m.group("id")}</a>', esc)
    esc = re.sub(r"\$(?P<id>0x[0-9A-Fa-f]+)", lambda m: f'<a href="#sym-{m.group("id")}" class="jump jump-symbol">${m.group("id")}</a>', esc)
    esc = re.sub(
        r"(?<![\w$@])(?P<id>[ACEL]0x[0-9A-Fa-f]+)",
        lambda m: f'<a href="#nav-{m.group("id")}" class="jump jump-analysis">{m.group("id")}</a>',
        esc,
    )
    return esc


LUA_HIGHLIGHT_RE = re.compile(
    r'''(?P<string>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')'''
    r'''|(?P<number>\b(?:0[xX][0-9A-Fa-f]+|\d+(?:\.\d+)?)\b)'''
    r'''|(?P<keyword>\b(?:and|break|do|else|elseif|end|for|function|goto|if|in|local|not|or|repeat|return|then|until|while)\b)'''
    r'''|(?P<literal>\b(?:true|false|nil)\b)'''
    r'''|(?P<call>\b[A-Za-z_]\w*(?=\s*\())'''
    r'''|(?P<operator>\.\.|==|~=|<=|>=|[-+*/%^#=<>])'''
)


def _safe_arithmetic(expression: str):
    try:
        tree = ast.parse(expression.strip().replace("^", "**"), mode="eval")
    except SyntaxError:
        return None
    operators = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b, ast.Div: lambda a, b: a / b, ast.Mod: lambda a, b: a % b, ast.Pow: lambda a, b: a ** b}
    def evaluate(node):
        if isinstance(node, ast.Expression): return evaluate(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)): return node.value
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            value = evaluate(node.operand); return value if isinstance(node.op, ast.UAdd) else -value
        if isinstance(node, ast.BinOp) and type(node.op) in operators:
            return operators[type(node.op)](evaluate(node.left), evaluate(node.right))
        raise ValueError
    try:
        value = evaluate(tree)
        return value if isinstance(value, (int, float)) and abs(value) < 1e100 else None
    except (ValueError, ZeroDivisionError, OverflowError):
        return None


def fold_previews(text: str) -> list[tuple[int, int, str]]:
    previews = []
    char_call = r"(?:string\s*\.\s*)?char\s*\(\s*(?:\d+\s*,\s*)*\d+\s*\)"
    for match in re.finditer(rf"{char_call}(?:\s*\.\.\s*{char_call})+", text):
        values = [int(item) for item in re.findall(r"\d+", match.group(0))]
        if values and all(0 <= value <= 255 for value in values):
            previews.append((match.start(), match.end(), bytes(values).decode("latin1")))
    char_re = re.compile(r"(?:string\s*\.\s*)?char\s*\(\s*((?:\d+\s*,\s*)*\d+)\s*\)")
    for match in char_re.finditer(text):
        values = [int(item) for item in re.findall(r"\d+", match.group(1))]
        if values and all(0 <= value <= 255 for value in values):
            previews.append((match.start(), match.end(), bytes(values).decode("latin1")))
    for match in STRING_TOKEN.finditer(text):
        if match[0].startswith("["):
            continue  # Long strings do not process escapes.
        raw = match.group(0)[1:-1]
        if "\\" not in raw:
            continue
        decoded = re.sub(r"\\(\d{1,3}|[abfnrtv\\'\"])", lambda m: chr(int(m.group(1))) if m.group(1).isdigit() and int(m.group(1)) <= 255 else {"a":"\a","b":"\b","f":"\f","n":"\n","r":"\r","t":"\t","v":"\v","\\":"\\","'":"'",'"':'"'}.get(m.group(1), m.group(0)), raw)
        if decoded != raw:
            previews.append((match.start(), match.end(), decoded))
    arithmetic_re = re.compile(r"(?<![\w.])\(?\s*-?\d+(?:\.\d+)?(?:\s*[+\-*/%^]\s*-?\d+(?:\.\d+)?)+\s*\)?")
    for match in arithmetic_re.finditer(text):
        value = _safe_arithmetic(match.group(0))
        if value is not None:
            previews.append((match.start(), match.end(), str(value)))
    selected = []
    for item in sorted(previews, key=lambda x: (x[0], -(x[1] - x[0]))):
        if not selected or item[0] >= selected[-1][1]: selected.append(item)
    return selected


def _highlight_tokens(text: str, tokens: bool = True) -> str:
    if not tokens:
        return html.escape(text)
    chunks = []
    cursor = 0
    for match in LUA_HIGHLIGHT_RE.finditer(text):
        chunks.append(html.escape(text[cursor:match.start()]))
        token_type = match.lastgroup or "token"
        chunks.append(f'<span class="tok-{token_type}">{html.escape(match.group(0))}</span>')
        cursor = match.end()
    chunks.append(html.escape(text[cursor:]))
    return "".join(chunks)


def highlight_lua(text: str, tokens: bool = True) -> str:
    """Highlight Lua and wrap statically foldable expressions with previews."""
    previews = fold_previews(text)
    if not previews:
        return _highlight_tokens(text, tokens)
    chunks, cursor = [], 0
    for start, end, preview in previews:
        chunks.append(_highlight_tokens(text[cursor:start], tokens))
        chunks.append(f'<span class="fold-preview" title="folded: {html.escape(preview, quote=True)}">{_highlight_tokens(text[start:end], tokens)}</span>')
        cursor = end
    chunks.append(_highlight_tokens(text[cursor:], tokens))
    return "".join(chunks)


def annotation_nav_id(text: str) -> str:
    """Return a navigation target id for annotation definitions."""
    patterns = (
        r"^-- cond (?P<id>C0x[0-9A-Fa-f]+)$",
        r"^-- cond-step (?P<id>E0x[0-9A-Fa-f]+)\b",
        r"^-- eval (?P<id>A0x[0-9A-Fa-f]+)\b",
        r"^-- (?P<id>L0x[0-9A-Fa-f]+) label\b",
    )
    for pattern in patterns:
        m = re.match(pattern, text)
        if m:
            return f' id="nav-{m.group("id")}"'
    return ""


def build_statement_cfg(stmts: list[Statement]) -> dict:
    """Build statement-level nodes and edges from resolved flow annotations."""
    nodes = []
    edges = []
    seen: set[tuple[str, str, str]] = set()
    block_meta, _ = match_blocks(stmts)
    # Visit scopes in source order. A declaration belongs to its enclosing
    # scope and its closing statement belongs to the deferred body.
    scopes = []
    for index, st in enumerate(stmts):
        while scopes and scopes[-1][0]<index:
            scopes.pop()
        scope = scopes[-1][1] if scopes else "<main>"
        frame = block_meta.get(index)
        if frame and frame["kind"]=="function":
            name = extract_function_name(st.text) or f"<function@{st.src_line}>"
            scopes.append((frame["end"],name))
        if st.kind == "comment":
            continue
        nodes.append({
            "id": st.sid,
            "text": st.text,
            "line": st.src_line,
            "kind": st.kind,
            "scope": scope,
        })

        def add(dst: str, label: str) -> None:
            key = (st.sid, dst, label)
            if key not in seen:
                seen.add(key)
                edges.append({"from": st.sid, "to": dst, "label": label})

        for ann in st.annotations:
            m = re.match(r"^-- branch true -> @(?P<t>0x[0-9A-F]+) \| false -> @(?P<f>0x[0-9A-F]+)$", ann)
            if m:
                add(m.group("t"), "true")
                add(m.group("f"), "false")
                continue
            m = re.match(r"^-- branch true -> @(?P<t>0x[0-9A-F]+) \| false -> <exit>$", ann)
            if m:
                add(m.group("t"), "true")
                continue
            m = re.match(r"^-- branch true -> <exit> \| false -> @(?P<f>0x[0-9A-F]+)$", ann)
            if m:
                add(m.group("f"), "false")
                continue
            m = re.match(r"^-- branch -> @(?P<dst>0x[0-9A-F]+)$", ann)
            if m:
                add(m.group("dst"), "branch")
                continue
            m = re.match(r"^-- (?P<label>next|loop|break) -> @(?P<dst>0x[0-9A-F]+)$", ann)
            if m:
                add(m.group("dst"), m.group("label"))
                continue
            m = re.match(r"^-- goto .* -> @(?P<dst>0x[0-9A-F]+)$", ann)
            if m:
                add(m.group("dst"), "goto")
                continue
            m = re.match(r"^-- \$0x[0-9A-F]+ call (?P<name>.*?) -> @(?P<dst>0x[0-9A-F]+) \|", ann)
            if m:
                add(m.group("dst"), f"call {m.group('name')}")

    return {"nodes": nodes, "edges": edges}


def build_cfg(stmts: list[Statement]) -> dict:
    """Coalesce straight-line statement runs into IDA-style basic blocks."""
    statement_cfg = build_statement_cfg(stmts)
    statement_nodes = statement_cfg["nodes"]
    statement_edges = statement_cfg["edges"]
    node_by_id = {node["id"]: node for node in statement_nodes}
    outgoing = {node["id"]: [] for node in statement_nodes}
    incoming = {node["id"]: [] for node in statement_nodes}
    for edge in statement_edges:
        if edge["from"] in outgoing and edge["to"] in incoming:
            outgoing[edge["from"]].append(edge)
            incoming[edge["to"]].append(edge)

    assigned: set[str] = set()
    blocks = []
    statement_to_block: dict[str, str] = {}
    ordered_nodes = sorted(statement_nodes, key=lambda node: int(node["id"][2:], 16))

    for first in ordered_nodes:
        if first["id"] in assigned:
            continue
        members = [first]
        member_ids = {first["id"]}
        assigned.add(first["id"])
        current = first
        while True:
            edges = outgoing[current["id"]]
            if len(edges) != 1 or edges[0]["label"] != "next":
                break
            next_id = edges[0]["to"]
            next_node = node_by_id.get(next_id)
            if (
                next_node is None
                or next_id in assigned
                or next_node["scope"] != first["scope"]
                or len(incoming[next_id]) != 1
                or any(edge["to"] in member_ids for edge in outgoing[next_id])
            ):
                break
            members.append(next_node)
            member_ids.add(next_id)
            assigned.add(next_id)
            current = next_node

        block_id = first["id"]
        for member in members:
            statement_to_block[member["id"]] = block_id
        blocks.append({
            "id": block_id,
            "text": "\n".join(member["text"] for member in members),
            "line": first["line"],
            "end_line": members[-1]["line"],
            "kind": first["kind"] if len(members) == 1 else "block",
            "scope": first["scope"],
            "statements": [member["id"] for member in members],
        })

    block_edges = []
    seen: set[tuple[str, str, str]] = set()
    for edge in statement_edges:
        source = statement_to_block.get(edge["from"])
        target = statement_to_block.get(edge["to"])
        if source is None or target is None or (source == target and edge["from"]!=edge["to"]):
            continue
        key = (source, target, edge["label"])
        if key not in seen:
            seen.add(key)
            block_edges.append({"from": source, "to": target, "label": edge["label"]})

    return {"nodes": blocks, "edges": block_edges, "statement_to_block": statement_to_block}


def display_cfg(cfg: dict) -> dict:
    """Hide isolated closers and route through no-op else markers in the viewer only."""
    nodes = {n["id"]: n for n in cfg["nodes"]}
    incoming, outgoing = set(), {}
    for edge in cfg["edges"]:
        incoming.add(edge["to"])
        outgoing.setdefault(edge["from"], []).append(edge)
    hidden = set()
    redirects = {}
    for key, node in nodes.items():
        exits = outgoing.get(key, [])
        if node["text"] == "end" and key not in incoming and not exits:
            hidden.add(key)
        if node["text"] == "else" and len(exits) == 1 and key in incoming:
            dest = nodes.get(exits[0]["to"])
            if (exits[0]["label"] == "branch" and dest and dest["scope"] == node["scope"]
                    and dest["text"] != "else"):
                redirects[key] = dest["id"]
                hidden.add(key)
    return {
        "nodes": [node for key, node in nodes.items() if key not in hidden],
        "edges": [dict(edge, to=redirects.get(edge["to"], edge["to"]))
                  for edge in cfg["edges"] if edge["from"] not in hidden],
        "statement_to_block": {sid: redirects.get(block, block)
                               for sid, block in cfg["statement_to_block"].items()
                               if block not in hidden or block in redirects},
    }


LUA_KEYWORDS = {
    "and", "break", "do", "else", "elseif", "end", "false", "for", "function",
    "goto", "if", "in", "local", "nil", "not", "or", "repeat", "return", "then",
    "true", "until", "while",
}


def build_xrefs(stmts: list[Statement]) -> dict:
    """Build a conservative symbol/string cross-reference index."""
    function_names = {name for st in stmts if (name := extract_function_name(st.text))}
    symbols: dict[str, dict] = {}
    strings: dict[str, set[str]] = {}

    def symbol(name: str) -> dict:
        return symbols.setdefault(name, {
            "name": name,
            "kind": "function" if name in function_names else "variable",
            "definitions": set(),
            "writes": set(),
            "reads": set(),
            "calls": set(),
        })

    identifier_re = re.compile(r"(?<![\w])([A-Za-z_]\w*(?:(?:\.|:)[A-Za-z_]\w*)*)")

    for st in stmts:
        if st.kind == "comment":
            continue
        text = st.text.strip()
        definitions: set[str] = set()
        writes: set[str] = set()
        read_source = text
        function_name = extract_function_name(text)
        if function_name:
            read_source = ""
            definitions.add(function_name)
            match = re.search(r"\((.*?)\)", text)
            if match:
                definitions.update(
                    part.strip() for part in match.group(1).split(",")
                    if re.match(r"^[A-Za-z_]\w*$", part.strip())
                )
        else:
            local_match = re.match(r"^local\s+(.+?)(?:\s*=|$)", text)
            if local_match:
                definitions.update(
                    part.strip() for part in local_match.group(1).split(",")
                    if re.match(r"^[A-Za-z_]\w*$", part.strip())
                )
            for_match = re.match(r"^for\s+(.+?)\s+(?:in\b|=)", text)
            if for_match:
                definitions.update(
                    part.strip() for part in for_match.group(1).split(",")
                    if re.match(r"^[A-Za-z_]\w*$", part.strip())
                )
            assignment = find_top_level_assignment(text)
            if assignment is not None:
                lhs = re.sub(r"^local\s+", "", text[:assignment].strip())
                read_source = text[assignment + 1:]
                writes.update(
                    part.strip() for part in lhs.split(",")
                    if re.match(r"^[A-Za-z_]\w*(?:(?:\.|:)[A-Za-z_]\w*)*$", part.strip())
                )

        for name in definitions:
            entry = symbol(name)
            entry["definitions"].add(st.sid)
            entry["writes"].add(st.sid)
        for name in writes:
            symbol(name)["writes"].add(st.sid)
        for name, _ in st.calls:
            symbol(name)["calls"].add(st.sid)

        excluded = LUA_KEYWORDS | definitions
        for match in identifier_re.finditer(mask_strings(read_source)):
            name = match.group(1)
            if name.split(".")[0].split(":")[0] not in excluded and name not in excluded:
                symbol(name)["reads"].add(st.sid)
        for match in STRING_TOKEN.finditer(text):
            strings.setdefault(match.group(0), set()).add(st.sid)

    serialized = []
    for entry in symbols.values():
        serialized.append({
            **{key: value for key, value in entry.items() if not isinstance(value, set)},
            "definitions": sorted(entry["definitions"]),
            "writes": sorted(entry["writes"]),
            "reads": sorted(entry["reads"]),
            "calls": sorted(entry["calls"]),
        })
    serialized.sort(key=lambda item: (item["kind"] != "function", item["name"].lower()))
    string_items = [
        {"value": value, "references": sorted(references)}
        for value, references in strings.items()
    ]
    string_items.sort(key=lambda item: item["value"])
    return {"symbols": serialized, "strings": string_items}


def build_project(inp: Path, stmts: list[Statement], existing: dict | None = None) -> dict:
    """Create or refresh a persistent luaRE analysis project."""
    existing = existing or {}
    user = existing.get("user") if isinstance(existing.get("user"), dict) else {}
    return {
        "version": 1,
        "source": str(inp.resolve()),
        "source_hash": hashlib.sha256(inp.read_bytes()).hexdigest(),
        "analysis": {
            "xrefs": build_xrefs(stmts),
            "cfg": build_cfg(stmts),
        },
        "user": {
            "renames": user.get("renames", {}),
            "symbol_comments": user.get("symbol_comments", {}),
            "statement_comments": user.get("statement_comments", {}),
            "bookmarks": user.get("bookmarks", []),
            "graph_layout": user.get("graph_layout", {}),
        },
    }


def render_html(
    stmts: list[Statement],
    meta: dict,
    title: str,
    trace_data: dict | None = None,
    live_debug: bool = False,
    project_data: dict | None = None,
    source_text: str | None = None,
    app_mode: bool = False,
    static_preview: bool = False,
    source_bytes: bytes | None = None,
) -> str:
    """Render source, runtime-order, and interactive CFG views."""
    compact_render = len(stmts) > 10000 or (source_text is not None and len(source_text) > 1_000_000)
    highlights = {}
    definitions = {}
    for st in stmts:
        name = extract_function_name(st.text)
        if name:
            definitions[meta["functions"][name]] = st.sid

    def render_statement(st: Statement, statement_prefix: str, nav_prefix: str) -> str:
        name = extract_function_name(st.text)
        symbol_attr = f' data-symbol="{meta["functions"][name]}"' if name else ""
        rows = []

        def annotation_kind(annotation: str) -> str:
            if annotation.startswith("-- @"):
                return "anchor"
            if re.match(r"^-- \$0x.*\b(?:def|call|eval-call)\b", annotation):
                return "symbol"
            if annotation.startswith(("-- cond ", "-- cond-step ")):
                return "condition"
            if annotation.startswith("-- branch"):
                return "branch"
            if annotation.startswith("-- eval "):
                return "evaluation"
            if annotation.startswith(("-- next ", "-- loop ", "-- break ", "-- return ", "-- goto ")):
                return "flow"
            if re.match(r"^-- L0x.* label ", annotation):
                return "label"
            return "note"

        def annotation_row(annotation: str) -> str:
            anchor_attr = annotation_nav_id(annotation)
            if anchor_attr and nav_prefix != "nav-":
                anchor_attr = anchor_attr.replace('id="nav-', f'id="{nav_prefix}', 1)
            return (
                f'<div class="line annotation annotation-{annotation_kind(annotation)}"{anchor_attr}>'
                f'<span class="src"></span>'
                f'<code>{anchorize_comment(annotation)}</code></div>'
            )

        if not compact_render:
            rows.append(annotation_row(f"-- @{st.sid} [src:{st.src_line}]"))
        if st.sid not in highlights:
            highlights[st.sid] = highlight_lua(st.text, tokens=not compact_render)
        rows.append(
            f'<div class="line code" id="{statement_prefix}{st.sid}" data-source-line="{st.src_line}"{symbol_attr}>'
            f'<span class="src">{st.src_line}</span><code>{highlights[st.sid]}</code></div>'
        )
        if not compact_render:
            rows.extend(annotation_row(annotation) for annotation in st.annotations)
        return "".join(rows)

    source_rows = []
    for st in stmts:
        if st.kind == "comment":
            source_rows.append(
                f'<div class="line comment"><span class="src">{st.src_line}</span>'
                f'<code>{html.escape(st.text) if compact_render else anchorize_comment(st.text)}</code></div>'
            )
        else:
            source_rows.append(
                f'<section class="statement-unit kind-{st.kind}" data-statement="{st.sid}">'
                f'{render_statement(st, "stmt-", "nav-")}</section>'
            )

    runtime_rows = []
    shared_flow = compact_render or len(stmts)>600 or (source_text is not None and len(source_text)>160000)
    if not shared_flow:
        runtime_order = sorted(
            (st for st in stmts if st.kind != "comment"),
            key=lambda st: int(st.sid[2:], 16),
        )
        for st in runtime_order:
            runtime_rows.append(
                f'<section class="statement-unit flow-unit kind-{st.kind}" data-statement="{st.sid}">'
                f'{render_statement(st, "flow-stmt-", "flow-nav-")}</section>'
            )

    def script_json(value) -> str:
        return (
            json.dumps(value, ensure_ascii=True)
            .replace("<", "\\u003C")
            .replace(">", "\\u003E")
            .replace("&", "\\u0026")
        )

    symbol_map = script_json({key[1:]: sid for key, sid in definitions.items()})
    # The desktop builds the project immediately before rendering. Reuse the
    # same analysis and send source strings once for all graph and trace views.
    analysis = (project_data or {}).get("analysis", {}) if app_mode else {}
    raw_cfg = analysis.get("cfg") or build_cfg(stmts)
    shown = display_cfg(raw_cfg)
    def pack_cfg(cfg):
        return {**cfg, "nodes": [{k:v for k,v in n.items() if k!="text"} for n in cfg["nodes"]]}
    cfg_json = script_json(pack_cfg(shown))
    xref_json = script_json(analysis.get("xrefs") or build_xrefs(stmts))
    trace_json = script_json(trace_data)
    statement_info_json = script_json([
        {"sid": st.sid, "line": st.src_line, "text": st.text}
        for st in stmts if st.kind != "comment"
    ])
    if source_text is None:
        source_lines = [""] * max((st.src_line for st in stmts), default=0)
        for st in stmts:
            separator = "; " if source_lines[st.src_line - 1] else ""
            source_lines[st.src_line - 1] += separator + st.text
        source_text = "\n".join(source_lines)
    source_text_json = script_json(source_text)
    from analysis_context import snapshot
    context = snapshot(source_bytes if source_bytes is not None else source_text.encode(),stmts,raw_cfg,meta)
    for item in context['statements']:
        item.pop('text')
    source_name_json = script_json(title)
    source_digest_json = script_json(hashlib.sha256(source_text.encode("utf-8")).hexdigest())
    live_debug_json = "true" if live_debug else "false"
    app_mode_json = "true" if app_mode else "false"
    project_json = script_json({**project_data, "analysis":{"cfg":pack_cfg(raw_cfg)}} if project_data else None)
    page = '''<!doctype html>
<html><head><meta charset="utf-8"><title>__TITLE__</title>
<style>
:root { color-scheme:dark; --bar-h:58px; --bg:#0b1016; --surface:#101720; --surface-2:#151e29; --surface-3:#1b2633; --line:#273444; --line-soft:#182330; --muted:#708095; --text:#d8e2ef; --accent:#78b9d4; --blue:#82aaff; --purple:#c099ff; --green:#9ecea8; --amber:#e5b875; --red:#e1848f; }
* { box-sizing:border-box; scrollbar-color:#334357 #0b1016; scrollbar-width:thin; }
::selection { background:#31516f; color:#f3f7fc; }
body { margin:0; background:var(--bg); color:var(--text); font:13.5px/1.55 "Cascadia Code","JetBrains Mono","SFMono-Regular",Consolas,monospace; letter-spacing:-.01em; }
body.graph-mode,body.debug-mode,body.analysis-mode,body.patch-mode,body.logger-mode,body.plugins-mode { overflow:hidden; }
#bar { position:sticky; top:0; z-index:20; min-height:var(--bar-h); display:flex; align-items:center; gap:20px; padding:9px 18px; background:#101720ed; border-bottom:1px solid #2b3949; box-shadow:0 8px 28px #05080d80; backdrop-filter:blur(16px); }
#brand { display:inline-flex; align-items:center; height:34px; padding:0 11px; border:1px solid #345064; border-radius:8px; background:linear-gradient(145deg,#172633,#111b24); color:#9bd4e8; font-weight:800; letter-spacing:.04em; box-shadow:inset 0 1px #ffffff0a; }
#tabs { display:flex; align-self:stretch; gap:3px; padding:3px; border:1px solid #253241; border-radius:9px; background:#0b1119; }
.tab { position:relative; border:0; border-radius:6px; padding:0 14px; background:transparent; color:#7f8fa4; font:inherit; font-size:12.5px; font-weight:600; line-height:1; cursor:pointer; transition:background .15s,color .15s,box-shadow .15s; }
.tab:hover { background:#17212d; color:#c9d5e3; }
.tab[aria-selected="true"] { background:#202d3b; color:#e6f0fa; box-shadow:0 1px 5px #0008,inset 0 1px #ffffff0a; }
.tab[aria-selected="true"]::after { content:""; position:absolute; left:14px; right:14px; bottom:2px; height:2px; border-radius:2px; background:var(--accent); box-shadow:0 0 10px #78b9d477; }
#hint { margin-left:auto; color:#66778c; white-space:nowrap; font-size:11.5px; }
.view { display:none; }
.view.active { display:block; }
.code-view { width:100%; max-width:1800px; margin:0 auto; padding:14px 12px 70px; }
.statement-unit { margin:0 0 7px; border:1px solid var(--line-soft); border-left:3px solid #2b3b4c; border-radius:7px; background:#0e151e; box-shadow:0 1px 0 #ffffff04; overflow:hidden; transition:border-color .14s,background .14s,box-shadow .14s; }
.statement-unit:hover { border-color:#33465b; border-left-color:#54728e; background:#101923; box-shadow:0 4px 14px #05080d55; }
.statement-unit.kind-if,.statement-unit.kind-elseif,.statement-unit.kind-while,.statement-unit.kind-for,.statement-unit.kind-repeat,.statement-unit.kind-until { border-left-color:#987747; }
.statement-unit.kind-function { border-left-color:#7662a5; }
.statement-unit.kind-terminal { border-left-color:#995764; }
.line { display:flex; min-height:19px; line-height:19px; white-space:pre-wrap; scroll-margin-top:78px; }
.src { width:64px; flex:none; text-align:right; padding-right:13px; color:#4f6075; user-select:none; font-size:11.5px; }
code { flex:1; min-width:0; padding-right:20px; overflow-wrap:anywhere; }
.code { min-height:31px; align-items:center; background:linear-gradient(90deg,#151e29 0,#111923 72%,#101720 100%); border-top:1px solid #1d2936; border-bottom:1px solid #1d2936; }
.code .src { color:#71839a; font-variant-numeric:tabular-nums; }
.code code { color:var(--text); font-size:14px; font-weight:500; line-height:22px; padding-top:4px; padding-bottom:4px; }
.annotation { color:var(--muted); font-size:11.5px; }
.annotation code { padding-top:1px; padding-bottom:1px; }
.annotation-anchor { min-height:22px; align-items:center; background:#0c131b; color:#65778d; }
.annotation-anchor code { font-size:11px; letter-spacing:.015em; }
.annotation:not(.annotation-anchor) code::before { content:"↳"; display:inline-block; width:19px; color:#3f5369; }
.annotation-flow code { color:#7899ad; }
.annotation-branch code,.annotation-condition code { color:#a89470; }
.annotation-symbol code { color:#9b8abb; }
.annotation-evaluation code { color:#748da3; }
.annotation-label code { color:#9b8f72; }
.comment { min-height:27px; align-items:center; margin:5px 3px; border-left:2px solid #315944; border-radius:0 5px 5px 0; background:#0d1817; }
.comment code { color:#6f9b82; font-style:italic; padding-top:3px; padding-bottom:3px; }
.flow-unit { margin-bottom:9px; }
a.jump { text-decoration:none; border-bottom:1px dotted currentColor; cursor:pointer; font-weight:650; }
a.jump-statement { color:#71b7d3; }
a.jump-symbol { color:#b49ae5; }
a.jump-analysis { color:#c49b69; }
a.jump:hover { color:#f1ca84; text-shadow:0 0 12px #e7ae5266; }
.tok-keyword { color:#c792ea; font-weight:650; }
.tok-string { color:#a8cf8c; }
.tok-number { color:#f0b878; }
.tok-literal { color:#ef8f9c; }
.tok-call { color:#79c7d9; }
.tok-operator { color:#89a8c4; }
.fold-preview { border-bottom:1px dotted #d4a85f; cursor:help; background:#a77b2815; }
.flash { animation:flash .8s ease-out; }
.statement-unit.runtime-current { border-color:#5699b8; border-left-color:#83c7df; box-shadow:0 0 0 1px #5699b844,0 0 24px #2c789044; }
@keyframes flash { from { background:#34536a; box-shadow:inset 3px 0 #8fd0e8; } to { background:transparent; box-shadow:inset 3px 0 transparent; } }
#graph-view { position:relative; height:calc(100vh - var(--bar-h)); overflow:hidden; background-color:#090e14; background-image:radial-gradient(#253444 1px,transparent 1px),linear-gradient(#0d141d99,#090e14); background-size:24px 24px,100% 100%; touch-action:none; }
#graph-world { position:absolute; left:0; top:0; transform-origin:0 0; }
#graph-edges { position:absolute; left:0; top:0; width:1px; height:1px; overflow:visible; pointer-events:none; }
#graph-nodes { position:absolute; left:0; top:0; }
.graph-node { position:absolute; width:280px; min-height:72px; border:1px solid #3b4c60; border-radius:9px; background:#111923; box-shadow:0 10px 28px #020408aa, inset 0 1px #ffffff08; cursor:grab; user-select:none; overflow:hidden; }
.graph-node:active { cursor:grabbing; }
.graph-node.control { border-color:#8d704b; }
.graph-node.terminal { border-color:#925664; }
.node-head { display:flex; justify-content:space-between; gap:8px; padding:7px 10px; background:linear-gradient(#1d2936,#19232f); border-bottom:1px solid #304052; color:#8dccdf; font-size:11.5px; font-weight:700; }
.node-line { color:#60738a; font-weight:500; }
.node-code { padding:11px; color:#dbe6f2; line-height:1.5; white-space:pre-wrap; overflow-wrap:anywhere; }
.graph-edge { fill:none; stroke:#607186; stroke-width:1.6; marker-end:url(#arrow); }
.graph-edge.true { stroke:#79b58a; }
.graph-edge.false { stroke:#cc7a7a; }
.graph-edge.loop, .graph-edge.goto { stroke:#c49a62; stroke-dasharray:5 4; }
.graph-edge.call { stroke:#a58bd4; stroke-dasharray:3 3; }
.edge-label { fill:#8495aa; font-size:11px; font-weight:600; paint-order:stroke; stroke:#090e14; stroke-width:5px; stroke-linejoin:round; }
#graph-tools { position:absolute; z-index:5; top:14px; left:14px; display:flex; gap:6px; align-items:center; padding:8px; border:1px solid #304155; border-radius:10px; background:#101821e8; box-shadow:0 10px 30px #020408aa,inset 0 1px #ffffff08; backdrop-filter:blur(12px); }
#graph-tools button,#scope-select { height:31px; border:1px solid #35465a; border-radius:6px; background:#192431; color:#cbd8e5; font:inherit; font-size:12px; font-weight:600; line-height:1; cursor:pointer; }
#graph-tools button { min-width:33px; padding:0 9px; }
#graph-tools button:hover,#scope-select:hover { border-color:#52708b; background:#202e3d; }
#graph-tools button:disabled { opacity:.35; cursor:default; border-color:#2d3948; background:#141d27; }
#scope-select { max-width:250px; padding:0 9px; }
#graph-page { min-width:48px; color:#9bacc0; text-align:center; font-size:11.5px; font-variant-numeric:tabular-nums; }
#graph-status { margin-left:6px; padding-right:4px; color:#718399; font-size:11.5px; white-space:nowrap; }
#debug-view { height:calc(100vh - var(--bar-h)); background:#0a0f15; }
#analysis-view { height:calc(100vh - var(--bar-h)); background:#0a0f15; }
#patch-view { height:calc(100vh - var(--bar-h)); background:#0a0f15; }
#logger-view { height:calc(100vh - var(--bar-h)); background:#0a0f15; }
#plugins-view { height:calc(100vh - var(--bar-h)); background:#0a0f15; }
#logger-shell { height:100%; display:grid; grid-template-rows:auto minmax(0,1fr); }
#logger-tools { min-height:48px; display:flex; align-items:center; gap:9px; padding:8px 14px; border-bottom:1px solid #263444; background:#101720; }
#logger-tools button { height:32px; padding:0 12px; border:1px solid #4a654e; border-radius:6px; background:#1a2b20; color:#b9ddc1; font:inherit; cursor:pointer; }
#logger-status { color:#d0a96f; overflow:hidden; white-space:nowrap; text-overflow:ellipsis; } #logger-sandbox { margin-left:auto; color:#65788d; font-size:11px; }
#logger-content { min-height:0; display:grid; grid-template-columns:minmax(420px,58%) minmax(320px,42%); }
#logger-reconstructed { width:100%; height:100%; resize:none; border:0; border-right:1px solid #263444; outline:0; padding:14px; background:#0b1118; color:#cbd8e4; font:13px/1.55 "Cascadia Code",Consolas,monospace; }
#logger-side { min-height:0; overflow:auto; padding:10px; }
.logger-event { padding:7px 9px; border-bottom:1px solid #1b2835; color:#8597aa; }
.logger-event code { color:#b9c8d7; } .logger-approval { padding:12px; border:1px solid #7e6131; border-radius:8px; background:#19150e; color:#e7c98e; }
.logger-actions { display:flex; gap:8px; margin-top:10px; } .logger-actions button { padding:6px 12px; }
.logger-input { width:min(420px,100%); height:32px; margin-top:10px; border:1px solid #40566b; border-radius:6px; background:#0d151e; color:#d6e1ec; padding:0 9px; font:inherit; }
#plugins-shell { height:100%; display:grid; grid-template-columns:310px minmax(0,1fr); }
#plugin-list { padding:12px; border-right:1px solid #263444; background:#0d141c; overflow:auto; }
.plugin-card { width:100%; margin-bottom:8px; padding:11px; text-align:left; border:1px solid #314154; border-radius:8px; background:#131d28; color:#d4deea; font:inherit; cursor:pointer; }
.plugin-card.selected { border-color:#6994ab; background:#1b2a37; } .plugin-card small { display:block; margin-top:4px; color:#74869a; }
#plugin-workspace { min-width:0; min-height:0; display:grid; grid-template-rows:auto auto minmax(0,1fr); }
#plugin-heading { padding:14px 16px 8px; font-size:16px; color:#a8d4e3; }
#plugin-controls { display:flex; flex-wrap:wrap; align-items:center; gap:12px; padding:8px 16px 14px; border-bottom:1px solid #263444; }
.plugin-option { color:#aab9c9; } .plugin-option input { margin-right:6px; }
#plugin-run,#plugin-use-patch,#plugin-copy { height:32px; padding:0 12px; border:1px solid #45647a; border-radius:6px; background:#192b38; color:#c7e2ec; font:inherit; cursor:pointer; }
#plugin-status { margin-left:auto; color:#d0a96f; }
#plugin-output { width:100%; height:100%; min-height:0; resize:none; border:0; outline:0; padding:14px; background:#0b1118; color:#cad7e4; font:13px/1.55 "Cascadia Code",Consolas,monospace; }
#patch-shell { height:100%; display:grid; grid-template-rows:auto minmax(0,1fr); }
#patch-tools { min-height:48px; display:flex; align-items:center; gap:7px; padding:8px 14px; border-bottom:1px solid #263444; background:#101720; }
#patch-tools button { height:31px; padding:0 11px; border:1px solid #35485c; border-radius:6px; background:#192532; color:#d2deea; font:inherit; font-size:12px; font-weight:600; cursor:pointer; }
#patch-tools button:hover { border-color:#587993; background:#21313f; }
#patch-status { margin-left:auto; color:#8395a9; font-size:11.5px; }
#patch-note { color:#c39b68; font-size:11.5px; }
#patch-editors { min-height:0; display:grid; grid-template-columns:1fr 1fr; }
.patch-pane { min-width:0; min-height:0; display:grid; grid-template-rows:34px minmax(0,1fr); }
.patch-pane:first-child { border-right:1px solid #2a394a; }
.patch-heading { display:flex; align-items:center; padding:0 13px; border-bottom:1px solid #22303f; background:#111923; color:#8396aa; font-size:11px; font-weight:750; letter-spacing:.06em; text-transform:uppercase; }
.patch-editor { width:100%; height:100%; min-width:0; min-height:0; resize:none; border:0; outline:0; margin:0; padding:14px 16px 60px; background:#0b1118; color:#d5dfeb; caret-color:#8fd0e5; font:13.5px/1.55 "Cascadia Code","JetBrains Mono","SFMono-Regular",Consolas,monospace; tab-size:2; white-space:pre; overflow:auto; }
.patch-editor[readonly] { background:#0d131a; color:#728397; }
#analysis-shell { height:100%; display:grid; grid-template-columns:330px minmax(0,1fr); }
#analysis-sidebar { min-height:0; display:grid; grid-template-rows:auto auto minmax(0,1fr) auto; border-right:1px solid #263444; background:#0d141c; }
#analysis-search { height:35px; margin:11px; border:1px solid #314256; border-radius:7px; background:#101923; color:#d4e0ec; padding:0 10px; font:inherit; outline:none; }
#analysis-search:focus { border-color:#6091aa; box-shadow:0 0 0 2px #3e718b33; }
#analysis-types { display:flex; gap:5px; padding:0 11px 10px; }
.analysis-type { border:1px solid #304154; border-radius:6px; background:#151f2a; color:#8091a5; padding:6px 10px; font:inherit; font-size:11.5px; font-weight:600; line-height:1; cursor:pointer; }
.analysis-type.active { border-color:#507890; background:#1b2b38; color:#bcd1df; }
#analysis-list { min-height:0; overflow:auto; }
.analysis-item { padding:8px 11px; border-top:1px solid #17232f; cursor:pointer; }
.analysis-item:hover,.analysis-item.selected { background:#162331; }
.analysis-name { color:#c5d3e1; overflow-wrap:anywhere; }
.analysis-item.selected .analysis-name { color:#8fd0e5; }
.analysis-meta { margin-top:2px; color:#607287; font-size:10.5px; }
#analysis-detail { min-height:0; overflow:auto; padding:18px; }
.analysis-heading { margin:0 0 4px; color:#dce7f2; font-size:19px; font-weight:700; }
.analysis-kind { color:#74869b; font-size:11.5px; }
.xref-group { margin-top:18px; border:1px solid #253444; border-radius:8px; background:#101923; overflow:hidden; }
.xref-title { padding:7px 10px; border-bottom:1px solid #263646; background:#17222e; color:#91a4b8; font-size:11px; font-weight:750; text-transform:uppercase; }
.xref-list { display:flex; flex-wrap:wrap; gap:7px; padding:10px; }
.xref-link { border:1px solid #355064; border-radius:5px; background:#12212b; color:#80bfd2; padding:5px 8px; font:inherit; font-size:11.5px; cursor:pointer; }
.xref-link:hover { border-color:#65a1bc; color:#b8e2ef; }
.xref-link.bookmarked { border-color:#a8874f; color:#e0b974; box-shadow:inset 0 0 0 1px #a8874f33; }
#project-tools { display:flex; gap:6px; padding:9px; border-top:1px solid #263444; }
#project-tools button,.project-editor button { border:1px solid #35485c; border-radius:6px; background:#182431; color:#aebfd0; padding:6px 9px; font:inherit; font-size:11px; cursor:pointer; }
#project-import { display:none; }
.project-editor { display:grid; grid-template-columns:100px minmax(0,1fr); gap:8px 10px; margin-top:15px; padding:12px; border:1px solid #2a3a4b; border-radius:8px; background:#101923; }
.project-editor label { color:#718399; padding-top:6px; }
.project-editor input,.project-editor textarea { width:100%; border:1px solid #304357; border-radius:6px; background:#0c141d; color:#cedae6; padding:7px 9px; font:inherit; resize:vertical; }
.project-editor button { grid-column:2; justify-self:start; }
#debug-shell { height:100%; display:grid; grid-template-rows:auto minmax(0,1fr); }
#debug-tools { display:flex; align-items:center; gap:7px; min-height:50px; padding:8px 14px; border-bottom:1px solid #263444; background:#101720; }
#debug-tools button { height:32px; min-width:34px; padding:0 10px; border:1px solid #35485c; border-radius:6px; background:#192532; color:#d2deea; font:inherit; font-size:12px; font-weight:600; line-height:1; cursor:pointer; }
#debug-tools button:hover { border-color:#587993; background:#21313f; }
#debug-tools button:disabled { opacity:.35; cursor:default; }
#debug-tools input { width:82px; height:32px; border:1px solid #35485c; border-radius:6px; background:#0d151e; color:#d2deea; padding:0 8px; font:inherit; }
#debug-tools #live-input { width:180px; }
.live-separator { width:1px; height:24px; margin:0 3px; background:#304052; }
#live-status { min-width:64px; color:#d2a66e; font-size:11.5px; }
#trace-position { min-width:92px; color:#a7b7c9; text-align:center; font-variant-numeric:tabular-nums; }
#trace-summary { margin-left:auto; color:#718398; font-size:11.5px; }
#debug-content { min-height:0; display:grid; grid-template-columns:minmax(500px,64%) minmax(340px,36%); grid-template-rows:minmax(260px,1fr) minmax(120px,24%); }
#debug-source { min-height:0; overflow:auto; grid-column:1; grid-row:1; padding:8px 0 20px; border-right:1px solid #263444; border-bottom:1px solid #263444; background:#0b1118; }
.debug-source-row { position:relative; display:grid; grid-template-columns:26px 58px minmax(0,1fr); min-height:28px; align-items:stretch; border-left:3px solid transparent; color:#d4deea; cursor:default; }
.debug-source-row:hover { background:#111d28; }
.debug-source-row.cursor { background:#162331; }
.debug-source-row.current { border-left-color:#e3b46f; background:linear-gradient(90deg,#3b3020 0,#211e19 18%,#141b22 100%); box-shadow:inset 0 1px #d8aa5d22,inset 0 -1px #d8aa5d22; }
.debug-source-row.current .debug-code::before { content:"▶"; position:absolute; left:-18px; color:#efbd70; }
.debug-breakpoint { position:relative; border:0; background:transparent; cursor:pointer; }
.debug-breakpoint::after { content:""; position:absolute; width:10px; height:10px; left:7px; top:9px; border:1px solid #526274; border-radius:50%; opacity:.38; }
.debug-source-row:hover .debug-breakpoint::after { opacity:.8; }
.debug-source-row.has-breakpoint .debug-breakpoint::after { border-color:#f18691; background:#d95765; box-shadow:0 0 8px #d9576577; opacity:1; }
.debug-line { padding:4px 12px 3px 0; color:#5c6e83; text-align:right; font-size:11.5px; font-variant-numeric:tabular-nums; user-select:none; }
.debug-code { position:relative; min-width:0; padding:3px 18px 3px 5px; white-space:pre-wrap; overflow-wrap:anywhere; font-size:13.5px; line-height:22px; }
#trace-events { min-height:0; overflow:auto; grid-column:1; grid-row:2; border-right:1px solid #263444; background:#0c1219; }
.trace-event { display:grid; grid-template-columns:58px 76px 72px minmax(0,1fr); gap:7px; align-items:center; min-height:34px; padding:5px 10px; border-bottom:1px solid #17222e; color:#8292a6; cursor:pointer; }
.trace-event:hover { background:#121d28; }
.trace-event.selected { background:#172838; color:#d5e1ed; box-shadow:inset 3px 0 #72b7d2; }
.trace-seq { color:#506176; text-align:right; font-size:11px; }
.trace-kind { color:#b59add; font-weight:700; font-size:11px; }
.trace-location { color:#d0a56e; font-size:11px; }
.trace-code { overflow:hidden; color:#b8c6d6; text-overflow:ellipsis; white-space:nowrap; }
#debug-inspector { min-height:0; overflow:auto; grid-column:2; grid-row:1 / 3; padding:12px; background:#0d141c; }
.debug-empty { display:grid; place-items:center; height:100%; padding:40px; color:#718296; text-align:center; line-height:1.8; }
.inspect-grid { display:grid; grid-template-columns:repeat(2,minmax(260px,1fr)); gap:10px; }
.inspect-panel { min-width:0; border:1px solid #253343; border-radius:8px; background:#101923; overflow:hidden; }
.inspect-panel.wide { grid-column:1/-1; }
.inspect-title { padding:7px 10px; border-bottom:1px solid #263646; background:#17222e; color:#9fb1c4; font-size:11px; font-weight:750; letter-spacing:.055em; text-transform:uppercase; }
.inspect-body { max-height:280px; overflow:auto; }
.value-row,.stack-row,.console-row { display:grid; grid-template-columns:minmax(90px,32%) minmax(0,1fr); gap:10px; padding:6px 9px; border-bottom:1px solid #192531; }
.value-row.editable { grid-template-columns:minmax(90px,32%) minmax(0,1fr) 42px; align-items:center; }
.value-edit { width:40px; height:24px; border:1px solid #34485b; border-radius:5px; background:#172431; color:#82bdd0; cursor:pointer; font:10.5px/1 inherit; }
.value-edit:hover { border-color:#6391aa; background:#203242; color:#c2e3ee; }
.variables-state { grid-column:1/-1; display:flex; align-items:center; min-height:34px; padding:7px 10px; border:1px solid #294154; border-radius:7px; background:#10202b; color:#8fc3d5; font-size:11.5px; }
.variables-state.readonly { border-color:#343f4d; background:#121920; color:#77889b; }
.value-name { color:#80bfd1; overflow-wrap:anywhere; }
.value-data { color:#c5d2df; white-space:pre-wrap; overflow-wrap:anywhere; }
.value-type { color:#617389; }
.stack-row { grid-template-columns:38px minmax(0,1fr) 70px; color:#aebdcc; }
.stack-line { color:#697c92; text-align:right; }
.console-row { display:block; color:#a9c6ae; white-space:pre-wrap; }
.event-meta { display:grid; grid-template-columns:110px minmax(0,1fr); gap:6px 12px; padding:9px; }
.event-meta dt { color:#66798f; }
.event-meta dd { margin:0; color:#c4d1de; overflow-wrap:anywhere; }
.approval-panel { grid-column:1/-1; border:1px solid #7e6131; background:#19150e; }
.approval-call { padding:11px; color:#f2cf8e; font-family:var(--mono); overflow-wrap:anywhere; }
.approval-effects { padding:0 11px 11px; color:#aebccd; white-space:pre-wrap; }
.approval-actions { display:flex; gap:8px; padding:0 11px 11px; }
.approval-actions button { padding:6px 14px; }
.approval-actions .deny { color:#ffabb3; border-color:#7b3e47; }
.approval-actions .approve { color:#9fe0bd; border-color:#3d7657; }
@media (max-width:800px) { #hint { display:none; } #bar { gap:10px; padding-left:10px; padding-right:10px; } .tab { padding:0 9px; } .code-view { padding-left:5px; padding-right:5px; } }
@media (max-width:980px) { #debug-content { grid-template-columns:1fr; grid-template-rows:minmax(260px,48%) 150px minmax(220px,1fr); } #debug-source { grid-column:1; grid-row:1; border-right:0; } #trace-events { grid-column:1; grid-row:2; border-right:0; border-bottom:1px solid #263444; } #debug-inspector { grid-column:1; grid-row:3; } .inspect-grid { grid-template-columns:1fr; } }
@media (max-width:760px) { #analysis-shell { grid-template-columns:240px minmax(0,1fr); } }
@media (max-width:800px) { #patch-editors { grid-template-columns:1fr; grid-template-rows:38% 62%; } .patch-pane:first-child { border-right:0; border-bottom:1px solid #2a394a; } }
</style></head>
<body>
<header id="bar"><span id="brand">luaRE</span><nav id="tabs" aria-label="Views">
<button class="tab" data-view="source" aria-selected="true">Source</button>
<button class="tab" data-view="flow" aria-selected="false">Execution Flow</button>
<button class="tab" data-view="graph" aria-selected="false">Graph</button>
<button class="tab" data-view="analysis" aria-selected="false">Analysis</button>
<button class="tab" data-view="patch" aria-selected="false">Patch</button>
<button class="tab" data-view="debug" aria-selected="false">Debug Trace</button>
<button class="tab" id="logger-tab" data-view="logger" aria-selected="false">Logger</button>
<button class="tab" id="plugins-tab" data-view="plugins" aria-selected="false" hidden>Plugins</button>
</nav><span id="hint">click anchors to jump · Backspace / Alt+Left to return</span></header>
<main>
<div id="source-view" class="view code-view active">__SOURCE_ROWS__</div>
<div id="flow-view" class="view code-view">__FLOW_ROWS__</div>
<div id="graph-view" class="view">
  <div id="graph-tools"><select id="scope-select" title="Graph scope"></select>
    <button id="graph-prev" title="Previous node range">‹</button><span id="graph-page">1 / 1</span><button id="graph-next" title="Next node range">›</button>
    <button id="zoom-out" title="Zoom out">−</button><button id="zoom-in" title="Zoom in">+</button>
    <button id="fit-graph" title="Fit graph">Fit</button><button id="reset-graph" title="Reset node layout">Reset</button>
    <span id="graph-status"></span></div>
  <div id="graph-world"><svg id="graph-edges"><defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M0 0 L10 5 L0 10z" fill="#607186"/></marker></defs></svg><div id="graph-nodes"></div></div>
</div>
<div id="analysis-view" class="view"><div id="analysis-shell">
  <aside id="analysis-sidebar"><input id="analysis-search" type="search" placeholder="Search symbols / strings">
    <div id="analysis-types"><button class="analysis-type active" data-analysis-type="symbols">Symbols</button><button class="analysis-type" data-analysis-type="strings">Strings</button></div>
    <div id="analysis-list"></div><div id="project-tools"><button id="project-export">Export Project</button><button id="project-import-button">Import</button><input id="project-import" type="file" accept="application/json"></div></aside>
    <section id="analysis-detail"><div class="debug-empty">Select a symbol or string to inspect cross-references.</div></section>
</div></div>
<div id="patch-view" class="view"><div id="patch-shell">
  <div id="patch-tools"><button id="patch-save">Save .patched.lua</button><button id="patch-reset">Reset Draft</button><button id="patch-copy">Copy</button><span id="patch-note">Browser-only draft · current debug process is unchanged</span><span id="patch-status">Unmodified</span></div>
  <div id="patch-editors"><section class="patch-pane"><div class="patch-heading">Original</div><textarea id="patch-original" class="patch-editor" readonly spellcheck="false"></textarea></section><section class="patch-pane"><div class="patch-heading">Patched Draft</div><textarea id="patch-draft" class="patch-editor" spellcheck="false"></textarea></section></div>
</div></div>
<div id="debug-view" class="view"><div id="debug-shell">
  <div id="debug-tools"><button id="trace-first" title="First event">|‹</button><button id="trace-prev" title="Previous event">‹</button>
    <span id="trace-position">0 / 0</span><button id="trace-next" title="Next event">›</button><button id="trace-last" title="Last event">›|</button>
    <button id="trace-source" title="Show selected event in Source">Source</button>
    <span class="live-separator live-only" hidden></span><button class="live-only" id="live-restart" title="Restart target (F2)" hidden>Restart F2</button><button class="live-only" id="live-step" title="Step Into (F7)" hidden>Step F7</button><button class="live-only" id="live-over" title="Step Over (F8)" hidden>Over F8</button>
    <button class="live-only" id="live-out" title="Step Out (Shift+F11)" hidden>Out</button><button class="live-only" id="live-runto" title="Run to selected source line (F4)" hidden>Run to Cursor F4</button><button class="live-only" id="live-continue" title="Continue (F5)" hidden>Continue F5</button>
    <input class="live-only" id="live-break-line" hidden type="number" min="1" placeholder="line"><button class="live-only" id="live-break" hidden>Break</button><span class="live-only" id="live-status" hidden></span>
    <input class="live-only" id="live-input" hidden type="text" placeholder="program input"><button class="live-only" id="live-input-send" hidden>Send Input</button>
    <span id="trace-summary"></span></div>
  <div id="debug-content"><div id="debug-source"></div><div id="trace-events"></div><div id="debug-inspector"></div></div>
</div></div>
<div id="logger-view" class="view"><div id="logger-shell">
  <div id="logger-tools"><select id="logger-runtime" aria-label="Logger runtime"><option value="isolated-luau">Isolated · Luau</option><option value="isolated-53">Isolated · Lua 5.3</option><option value="lua53">Trusted · Lua 5.3</option><option value="luau">Trusted · Luau</option></select><select id="logger-mode" aria-label="Lua 5.3 logging mode"><option value="native">Environment Logger</option><option value="behavior">Symbolic globals</option><option value="decoded">Loaded source (load)</option><optgroup label="VM diagnostics · slower"><option value="semantic">Semantic VM</option><option value="devirtualized">Devirtualized VM</option><option value="raw">Raw VM instructions</option></optgroup></select><button id="logger-run">Run Logger</button><button id="logger-stop" disabled>Stop</button><span id="logger-status">Idle</span><span id="logger-sandbox"></span></div>
  <div id="logger-content"><textarea id="logger-reconstructed" readonly spellcheck="false" placeholder="Runtime-reconstructed pseudo source appears here."></textarea><div id="logger-side"></div></div>
</div></div>
<div id="plugins-view" class="view"><div id="plugins-shell">
  <aside id="plugin-list"></aside>
  <section id="plugin-workspace"><div id="plugin-heading">Plugins</div><div id="plugin-controls"><span>Select a plugin.</span></div><div id="plugin-views"></div><textarea id="plugin-output" readonly spellcheck="false" placeholder="Plugin output appears here."></textarea></section>
</div></div>
</main>
<script>
const symbolMap = __SYMBOL_MAP__;
const graphData = __CFG_JSON__;
const xrefData = __XREF_JSON__;
const traceData = __TRACE_JSON__;
const statementInfo = __STATEMENT_INFO_JSON__;
const originalStatementText = Object.fromEntries(statementInfo.map(item=>[item.sid,item.text]));
const statementText = {...originalStatementText};
for (const item of statementInfo) {
  item.html=document.getElementById('stmt-'+item.sid)?.querySelector('code')?.innerHTML || '';
}
function hydrateGraph(data) {
  for (const node of data.nodes) node.text=node.statements.map(sid=>originalStatementText[sid]).join('\\n');
}
hydrateGraph(graphData);
const originalSource = __SOURCE_TEXT_JSON__;
const sourceName = __SOURCE_NAME_JSON__;
const sourceDigest = __SOURCE_DIGEST_JSON__;
const analysisSource = __ANALYSIS_CONTEXT__;
for(const s of analysisSource.statements)s.text=originalStatementText[s.id];
const liveDebug = __LIVE_DEBUG__;
const appMode = __APP_MODE__;
const embeddedProject = __PROJECT_JSON__;
if (embeddedProject) {
  embeddedProject.analysis.xrefs=xrefData;
  hydrateGraph(embeddedProject.analysis.cfg);
}
const historyStack = [];
let activeView = 'source';
const scrollByView = {source:0, flow:0};

// Large workspaces keep just one set of source nodes. Preserve their IDs,
 // event listeners, patch preview and scroll history while changing order.
let originalRows=null, orderedRows=null;
function orderFlow(entering) {
  const source=document.getElementById('source-view'), flow=document.getElementById('flow-view');
  if(!originalRows){
    originalRows=Array.from(source.childNodes);
    orderedRows=originalRows.filter(r=>r.dataset?.statement).sort((a,b)=>
      Number(a.dataset.statement)-Number(b.dataset.statement));
  }
  const fragment=document.createDocumentFragment();
  for(const node of entering?orderedRows:originalRows) fragment.appendChild(node);
  (entering?flow:source).replaceChildren(fragment);
}
const loggerRuntime=document.getElementById('logger-runtime');
loggerRuntime.value=appMode?'isolated-luau':'luau';
loggerRuntime.hidden=!appMode;
loggerRuntime.onchange=()=>switchView('logger');
function switchView(name) {
  if (name==='logger' && loggerRuntime.value!=='lua53') name='luau';
  if (name==='logger' || name==='luau') {
    if (loggerRuntime.disabled && (name==='luau') !== (loggerRuntime.value!=='lua53')) return;
    if(name==='logger')loggerRuntime.value='lua53';
    else if(loggerRuntime.value==='lua53')loggerRuntime.value='isolated-luau';
    loggerRuntime.dispatchEvent(new Event('runtimechange'));
    const bar=document.getElementById(name==='luau'?'event-actions':'logger-tools');
    if (loggerRuntime.parentNode!==bar) bar.prepend(loggerRuntime);
  }
  if (name === activeView) return;
  if (activeView === 'source' || activeView === 'flow') scrollByView[activeView] = window.scrollY;
  if (__SHARED_FLOW__ && (activeView==='flow' || name==='flow')) orderFlow(name==='flow');
  activeView = name;
  document.body.dataset.view = name;
  document.querySelectorAll('.tab').forEach(button => button.setAttribute('aria-selected', String(button.dataset.view === (name==='luau'?'logger':name))));
  document.querySelectorAll('.view').forEach(view => view.classList.toggle('active', view.id === name + '-view'));
  document.body.classList.toggle('graph-mode', name === 'graph');
  document.body.classList.toggle('debug-mode', name === 'debug');
  document.body.classList.toggle('analysis-mode', name === 'analysis');
  document.body.classList.toggle('patch-mode', name === 'patch');
  document.body.classList.toggle('logger-mode', name === 'logger' || name === 'luau');
  document.body.classList.toggle('plugins-mode', name === 'plugins');
  if (name === 'graph') { initGraph(); if (graph.traceDirty) { rebuildGraph(); graph.traceDirty=false; } }
  else if (name === 'debug') initTrace();
  else if (name === 'analysis') initAnalysis();
  else if (name === 'patch') initPatch();
  else if (name === 'logger') initLogger();
  else if (name === 'plugins') initPlugins();
  else requestAnimationFrame(() => window.scrollTo({top:scrollByView[name] || 0}));
}
document.querySelectorAll('.tab').forEach(button => button.addEventListener('click', () => switchView(button.dataset.view)));
async function openTargetFile() {
  if (!appMode || !window.pywebview?.api?.open_file) return;
  await window.pywebview.api.open_file();
}
if (appMode) {
  document.getElementById('logger-tab').hidden=false;
  document.getElementById('plugins-tab').hidden=false;
  document.getElementById('live-restart').textContent='Start / Restart F2';
  document.addEventListener('keydown',event => {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase()==='o') { event.preventDefault(); openTargetFile(); }
    else if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase()==='s' && activeView!=='patch') { event.preventDefault(); window.pywebview?.api?.save_project(!!event.shiftKey); }
  });
}

const loggerState={initialized:false,polling:false,autoPoll:false};
async function loggerRequest(path,body={}) {
  const response=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  const text=await response.text(); let result={};
  if (text) { try { result=JSON.parse(text); } catch(error) { throw new Error(`logger server returned invalid JSON (${response.status})`); } }
  if (!response.ok) throw new Error(result.error || 'logger request failed');
}
function renderLogger(state) {
  loggerState.run=state.run;
  loggerState.autoPoll=!!state.running || state.devirtualization_status==='running';
  document.getElementById('logger-status').textContent=state.error || state.devirtualization_error || (state.devirtualization_status ? `${state.status} / devirtualizer ${state.devirtualization_status}` : state.status) || 'idle';
  const mode=document.getElementById('logger-mode');
  if(state.mode) mode.value=state.mode;
  loggerRuntime.disabled=mode.disabled=!!state.running || state.status==='approval' || state.status==='input';
  const output=document.getElementById('logger-reconstructed');
  output.value=state.reconstructed || '';
  if(typeof Overview!=='undefined')Overview.legacy(state,output);
  output.placeholder=state.current?.message || loggerHint(mode.value,state.status);
  document.getElementById('logger-sandbox').textContent=state.runtime || '';
  const side=document.getElementById('logger-side'); side.textContent='';
  if (state.current?.event==='approval_required') {
    const card=document.createElement('div'); card.className='logger-approval';
    const title=document.createElement('div'); title.textContent='Approval required · '+(state.current.capability || 'protected operation');
    const call=document.createElement('code'); call.textContent=state.current.pseudo_source || state.current.callee || '';
    const actions=document.createElement('div'); actions.className='logger-actions';
    for (const decision of ['deny','approve']) { const button=document.createElement('button'); button.textContent=decision==='approve'?'Allow once':'Deny'; button.addEventListener('click',()=>loggerDecision(decision,state.current.request_id,state.run)); actions.appendChild(button); }
    card.append(title,call,actions); side.appendChild(card);
  } else if (state.current?.event==='input_request') {
    const card=document.createElement('div'); card.className='logger-approval';
    const title=document.createElement('div'); title.textContent='Program input required · '+JSON.stringify(state.current.formats || []);
    const field=document.createElement('input'); field.className='logger-input'; field.type='text'; field.placeholder='Input for sandboxed program';
    const actions=document.createElement('div'); actions.className='logger-actions'; const send=document.createElement('button'); send.textContent='Send input';
    const submit=()=>loggerInput(field.value,state.run,state.inputs?.length||0); send.addEventListener('click',submit); field.addEventListener('keydown',event=>{ if(event.key==='Enter'){ event.preventDefault(); submit(); }});
    actions.appendChild(send); card.append(title,field,actions); side.appendChild(card); setTimeout(()=>field.focus(),0);
  }
  for (const [index,value] of (state.inputs || []).entries()) { const row=document.createElement('div'); row.className='logger-event'; row.textContent=`input #${index+1}: ${JSON.stringify(value)}`; side.appendChild(row); }
  for (const event of (state.events || []).slice(-300).reverse()) {
    const row=document.createElement('div'); row.className='logger-event'; const code=document.createElement('code');
    code.textContent=event.symbolic_source || event.behavior_source || (event.event==='decoded_chunk' ? `stage ${event.stage_id} via ${event.callee} (${event.source_size || 0} bytes)` : '') || event.pseudo_source || event.message || event.event; row.append('#'+(event.seq || '?')+' '+(event.behavior_kind || event.event)+' ',code); side.appendChild(row);
  }
  document.getElementById('logger-run').disabled=!!state.running || state.status==='approval' || state.status==='input';
  document.getElementById('logger-stop').disabled=!state.running && state.status!=='approval' && state.status!=='input';
}
async function pollLogger() {
  if (!appMode) return;
  if (loggerState.polling) { loggerState.refresh=true; return; }
  loggerState.polling=true;
  try { const response=await fetch('/api/logger/state',{cache:'no-store'}); renderLogger(await response.json()); }
  catch (error) { document.getElementById('logger-status').textContent=error.message; }
  finally { loggerState.polling=false;
    clearTimeout(loggerState.timer);
    if (loggerState.refresh) { loggerState.refresh=false; pollLogger(); }
    else if (loggerState.initialized && loggerState.autoPoll) loggerState.timer=setTimeout(pollLogger,350); }
}
function loggerHint(mode,status){
  const done=status==='complete';
  if(mode==='native') return done?'No visible activity or return values.':'Records global writes, print, guarded calls and returns.';
  if(mode==='behavior') return 'Missing globals become symbolic objects. This can change control flow.';
  if(mode==='decoded') return done?'No loaded source captured. Try Environment Logger.':'Only source passed to load or loadstring appears here.';
  return 'VM diagnostics record internal instructions. For environment activity select Environment Logger.';
}
function initLogger() { if (loggerState.initialized) return;
  document.getElementById('logger-mode').onchange=e=>{
    const output=document.getElementById('logger-reconstructed');
    output.value=''; output.placeholder=loggerHint(e.target.value,'idle');
    document.getElementById('logger-side').replaceChildren();
    document.getElementById('logger-sandbox').textContent='';
    document.getElementById('logger-status').textContent='Idle';
  };
 loggerState.initialized=true; document.getElementById('logger-run').addEventListener('click',runLogger); document.getElementById('logger-stop').addEventListener('click',stopLogger); pollLogger(); }
async function runLogger() {
  if (!confirm('Run the Lua 5.3 logger? This executes the opened snapshot without OS isolation. Only run trusted code.')) return;
  loggerRuntime.disabled=document.getElementById('logger-mode').disabled=document.getElementById('logger-run').disabled=true;
  loggerState.autoPoll=true;
  try { await loggerRequest('/api/logger/start',{digest:sourceDigest,mode:document.getElementById('logger-mode').value}); pollLogger(); } catch(error) {
    loggerState.autoPoll=false;
    loggerRuntime.disabled=document.getElementById('logger-mode').disabled=document.getElementById('logger-run').disabled=false;
    document.getElementById('logger-status').textContent=error.message;
  } }
async function stopLogger() { try { await loggerRequest('/api/logger/stop',{digest:sourceDigest,run:loggerState.run}); pollLogger(); } catch(error) { document.getElementById('logger-status').textContent=error.message; } }
async function loggerDecision(decision,requestId,run) { try { await loggerRequest('/api/logger/decision',{decision,request_id:requestId,run,digest:sourceDigest}); pollLogger(); } catch(error) { document.getElementById('logger-status').textContent=error.message; } }
async function loggerInput(value,run,index) { try { await loggerRequest('/api/logger/input',{value,run,index,digest:sourceDigest}); pollLogger(); } catch(error) { document.getElementById('logger-status').textContent=error.message; } }

const pluginsState={initialized:false,plugins:[],selected:null,polling:false};
function selectPlugin(plugin) {
  if (pluginsState.selected?.id===plugin.id) return;
  pluginsState.selected=plugin;
  document.querySelectorAll('.plugin-card').forEach(card=>card.classList.toggle('selected',card.dataset.pluginId===plugin.id));
  document.getElementById('plugin-heading').textContent=plugin.name+' '+(plugin.version || '');
  const controls=document.getElementById('plugin-controls'); controls.textContent='';
  for (const option of (plugin.options || [])) {
    const label=document.createElement('label'); label.className='plugin-option'; const input=document.createElement('input'); input.type='checkbox'; input.dataset.optionId=option.id; input.checked=!!option.default; label.append(input,option.label); controls.appendChild(label);
  }
  const run=document.createElement('button'); run.id='plugin-run'; run.textContent='Analyze'; run.addEventListener('click',runPlugin);
  const use=document.createElement('button'); use.id='plugin-use-patch'; use.disabled=true; use.textContent='Use as Patch'; use.addEventListener('click',usePluginResult);
  const copy=document.createElement('button'); copy.id='plugin-copy'; copy.textContent='Copy'; copy.addEventListener('click',()=>navigator.clipboard?.writeText(document.getElementById('plugin-output').value));
  const status=document.createElement('span'); status.id='plugin-status'; status.textContent='Ready'; controls.append(run,use,copy,status);
  showPluginOutput(pluginsState.latest || {status:'idle'});
}
function renderPlugins(state) {
  pluginsState.plugins=state.plugins || [];
  const list=document.getElementById('plugin-list');
  if (!list.children.length) {
    for (const plugin of pluginsState.plugins) { const card=document.createElement('button'); card.className='plugin-card'; card.dataset.pluginId=plugin.id; card.append(document.createTextNode(plugin.name)); const detail=document.createElement('small'); detail.textContent=plugin.description || plugin.id; card.appendChild(detail); card.addEventListener('click',()=>selectPlugin(plugin)); list.appendChild(card); }
    if (pluginsState.plugins.length) selectPlugin(pluginsState.plugins[0]); else list.textContent='No plugins found in plugins/.';
  }
  const job=state.job || {}; const status=document.getElementById('plugin-status');
  if (status) status.textContent=job.error || job.status || 'idle';
  const run=document.getElementById('plugin-run'); if (run) run.disabled=job.status==='running';
  pluginsState.latest=job;
  if (pluginsState.selected) showPluginOutput(job);
  if (job.status==='running') setTimeout(pollPlugins,500);
}
async function pollPlugins() {
  if (!appMode || pluginsState.polling) return; pluginsState.polling=true;
  try { const response=await fetch('/api/plugins/state',{cache:'no-store'}); const state=await response.json(); if (!response.ok) throw new Error(state.error || 'plugin state failed'); renderPlugins(state); }
  catch(error) { const status=document.getElementById('plugin-status'); if(status) status.textContent=error.message; }
  finally { pluginsState.polling=false; }
}
function initPlugins() { if (pluginsState.initialized) { pollPlugins(); return; } pluginsState.initialized=true; pollPlugins(); }
async function runPlugin() {
  if (!pluginsState.selected) return; const options={}; document.querySelectorAll('#plugin-controls input[data-option-id]').forEach(input=>options[input.dataset.optionId]=input.checked);
  const status=document.getElementById('plugin-status'); status.textContent='starting';
  document.getElementById('plugin-run').disabled=true;
  showPluginOutput({status:'running'});
  try { const response=await fetch('/api/plugins/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({plugin_id:pluginsState.selected.id,options})}); const result=await response.json(); if(!response.ok) throw new Error(result.error || 'plugin start failed'); pollPlugins(); }
  catch(error) { status.textContent=error.message; document.getElementById('plugin-run').disabled=false; }
}
function usePluginResult() {
  const output=document.getElementById('plugin-output').value;
  if(!output || document.getElementById('plugin-use-patch').disabled) return;
  initPatch();
  if(patchDraft.value!==patchOriginal.value && patchDraft.value!==output &&
     !confirm('Replace your current patch draft with the plugin result?')) return;
  patchDraft.value=output;
  persistPatch();
  switchView('patch');
}

function statementTarget(sid) {
  const prefix = activeView === 'flow' ? 'flow-stmt-' : 'stmt-';
  return document.getElementById(prefix + sid) || document.getElementById('stmt-' + sid);
}
function targetFor(href) {
  if (href.startsWith('#sym-')) { const sid=symbolMap[href.slice(5)]; return sid ? statementTarget(sid) : null; }
  if (href.startsWith('#stmt-')) return statementTarget(href.slice(6));
  if (href.startsWith('#nav-') && activeView === 'flow') return document.getElementById('flow-' + href.slice(1)) || document.querySelector(href);
  return document.querySelector(href);
}
document.addEventListener('click', event => {
  const anchor=event.target.closest('a.jump'); if (!anchor) return; event.preventDefault();
  let target=targetFor(anchor.getAttribute('href')); if (!target) return;
  historyStack.push({view:activeView,top:window.scrollY});
  if (!target.getClientRects().length) target=target.closest('.statement-unit') || target;
  target.scrollIntoView({behavior:'smooth',block:'center'}); target.classList.add('flash'); setTimeout(() => target.classList.remove('flash'),900);
});
function goBack() {
  const previous=historyStack.pop(); if (!previous) return; switchView(previous.view);
  requestAnimationFrame(() => window.scrollTo({top:previous.top,behavior:'smooth'}));
}
document.addEventListener('keydown', event => {
  if ((event.key==='Backspace' && !/INPUT|TEXTAREA|SELECT/.test(event.target.tagName)) || (event.altKey && event.key==='ArrowLeft')) { event.preventDefault(); goBack(); }
});

const project = embeddedProject || {version:1,source:document.title,source_hash:document.title,analysis:{xrefs:xrefData,cfg:graphData},user:{renames:{},symbol_comments:{},statement_comments:{},bookmarks:[],graph_layout:{}}};
project.user ||= {}; project.user.renames ||= {}; project.user.symbol_comments ||= {}; project.user.statement_comments ||= {}; project.user.bookmarks ||= []; project.user.graph_layout ||= {};
const projectStorageKey='luare-project:'+project.source_hash;
try { const stored=JSON.parse(localStorage.getItem(projectStorageKey)); if (stored?.user) project.user={...project.user,...stored.user}; } catch (_) {}
function saveProjectLocal() { try { localStorage.setItem(projectStorageKey,JSON.stringify(project)); } catch (_) {} }
function renamed(name) { return project.user.renames[name] || name; }
const analysis = {initialized:false,type:'symbols',selected:null};
const analysisList=document.getElementById('analysis-list'), analysisDetail=document.getElementById('analysis-detail'), analysisSearch=document.getElementById('analysis-search');
function initAnalysis() {
  if (analysis.initialized) return; analysis.initialized=true;
  analysisSearch.addEventListener('input',renderAnalysisList);
  document.querySelectorAll('.analysis-type').forEach(button => button.addEventListener('click',() => {
    analysis.type=button.dataset.analysisType; analysis.selected=null;
    document.querySelectorAll('.analysis-type').forEach(item => item.classList.toggle('active',item===button)); renderAnalysisList();
    analysisDetail.innerHTML='<div class="debug-empty">Select an item to inspect cross-references.</div>';
  }));
  document.getElementById('project-export').addEventListener('click',exportProject);
  document.getElementById('project-import-button').addEventListener('click',() => document.getElementById('project-import').click());
  document.getElementById('project-import').addEventListener('change',importProject);
  renderAnalysisList();
}
function analysisItems() { return analysis.type==='symbols' ? xrefData.symbols : xrefData.strings; }
function renderAnalysisList() {
  analysisList.textContent=''; const query=analysisSearch.value.trim().toLowerCase();
  analysisItems().filter(item => ((item.name ? renamed(item.name) : item.value)+' '+(item.name || '')).toLowerCase().includes(query)).slice(0,2000).forEach(item => {
    const row=document.createElement('div'); row.className='analysis-item'+(analysis.selected===item?' selected':'');
    const name=document.createElement('div'); name.className='analysis-name'; name.textContent=item.name ? renamed(item.name) : item.value;
    const meta=document.createElement('div'); meta.className='analysis-meta';
    meta.textContent=analysis.type==='symbols' ? `${item.kind} · ${item.definitions.length} defs · ${item.reads.length+item.writes.length+item.calls.length} refs` : `${item.references.length} references`;
    row.append(name,meta); row.addEventListener('click',() => { analysis.selected=item; renderAnalysisList(); renderAnalysisDetail(item); }); analysisList.appendChild(row);
  });
}
function jumpToSource(sid) {
  historyStack.push({view:activeView,top:window.scrollY}); switchView('source');
  requestAnimationFrame(() => { const target=document.getElementById('stmt-'+sid); target?.scrollIntoView({behavior:'smooth',block:'center'}); target?.closest('.statement-unit')?.classList.add('flash'); });
}
function appendXrefGroup(container,title,references) {
  if (!references?.length) return; const group=document.createElement('section'); group.className='xref-group';
  const heading=document.createElement('div'); heading.className='xref-title'; heading.textContent=title;
  const list=document.createElement('div'); list.className='xref-list';
  references.forEach(sid => { const button=document.createElement('button'); button.className='xref-link'+(project.user.bookmarks.includes(sid)?' bookmarked':''); button.title='Click to open Source · right-click to toggle bookmark'; button.textContent='@'+sid+'  '+(statementText[sid] || ''); button.addEventListener('click',() => jumpToSource(sid)); button.addEventListener('contextmenu',event => { event.preventDefault(); const index=project.user.bookmarks.indexOf(sid); if (index>=0) project.user.bookmarks.splice(index,1); else project.user.bookmarks.push(sid); saveProjectLocal(); button.classList.toggle('bookmarked',index<0); }); list.appendChild(button); });
  group.append(heading,list); container.appendChild(group);
}
function renderAnalysisDetail(item) {
  analysisDetail.textContent=''; const heading=document.createElement('h2'); heading.className='analysis-heading'; heading.textContent=item.name ? renamed(item.name) : item.value;
  const kind=document.createElement('div'); kind.className='analysis-kind'; kind.textContent=analysis.type==='symbols' ? item.kind : 'string literal'; analysisDetail.append(heading,kind);
  if (analysis.type==='symbols') {
    const editor=document.createElement('div'); editor.className='project-editor';
    const renameLabel=document.createElement('label'); renameLabel.textContent='Display name'; const renameInput=document.createElement('input'); renameInput.value=project.user.renames[item.name] || '';
    const commentLabel=document.createElement('label'); commentLabel.textContent='Comment'; const commentInput=document.createElement('textarea'); commentInput.rows=3; commentInput.value=project.user.symbol_comments[item.name] || '';
    const save=document.createElement('button'); save.textContent='Save annotation'; save.addEventListener('click',() => { if (renameInput.value.trim()) project.user.renames[item.name]=renameInput.value.trim(); else delete project.user.renames[item.name]; if (commentInput.value.trim()) project.user.symbol_comments[item.name]=commentInput.value; else delete project.user.symbol_comments[item.name]; saveProjectLocal(); renderAnalysisList(); renderAnalysisDetail(item); });
    editor.append(renameLabel,renameInput,commentLabel,commentInput,save); analysisDetail.appendChild(editor);
    appendXrefGroup(analysisDetail,'Definitions',item.definitions); appendXrefGroup(analysisDetail,'Writes',item.writes);
    appendXrefGroup(analysisDetail,'Reads',item.reads); appendXrefGroup(analysisDetail,'Calls',item.calls);
  } else appendXrefGroup(analysisDetail,'References',item.references);
}
function exportProject() {
  const blob=new Blob([JSON.stringify(project,null,2)],{type:'application/json'}),url=URL.createObjectURL(blob),link=document.createElement('a');
  link.href=url; link.download=document.title.replace(/\\.[^.]+$/,'')+'.luare.json'; link.click(); setTimeout(() => URL.revokeObjectURL(url),1000);
}
async function importProject(event) {
  const file=event.target.files?.[0]; if (!file) return;
  try { const imported=JSON.parse(await file.text()); if (!imported.user) throw new Error('missing user project data'); project.user={...project.user,...imported.user}; saveProjectLocal(); renderAnalysisList(); if (analysis.selected) renderAnalysisDetail(analysis.selected); }
  catch (error) { alert('Invalid luaRE project: '+error.message); }
  event.target.value='';
}

const patchState = {initialized:false,storageKey:'luare-patch:'+sourceDigest};
const patchOriginal=document.getElementById('patch-original'), patchDraft=document.getElementById('patch-draft'), patchStatus=document.getElementById('patch-status');
function patchFilename() {
  const stem=sourceName.replace(/\\.luau?$/i,'');
  return /\\.luau$/i.test(sourceName)?stem+'.patched.luau':stem+'.patched.lua';
}
function updatePatchStatus(message) {
  if (typeof message!=='string' && patchState.unsaved) { patchStatus.textContent='Browser storage unavailable · download to keep edits'; return; }
  if (message) { patchStatus.textContent=message; return; }
  const original=originalSource.split(/\\r?\\n/), draft=patchDraft.value.split(/\\r?\\n/), count=Math.max(original.length,draft.length);
  let changed=0; for (let index=0; index<count; index++) if (original[index]!==draft[index]) changed++;
  patchStatus.textContent=changed ? `${changed} changed line${changed===1?'':'s'} · draft saved locally` : 'Unmodified';
}
function applyPatchPreview() {
  const originalLines=originalSource.split(/\\r?\\n/), patchedLines=patchDraft.value.split(/\\r?\\n/), compatible=originalLines.length===patchedLines.length;
  const counts=new Map(); statementInfo.forEach(item => counts.set(item.line,(counts.get(item.line)||0)+1));
  let ambiguous=0;
  statementInfo.forEach(item => {
    const canMap=compatible && counts.get(item.line)===1, text=canMap && originalLines[item.line-1]!==patchedLines[item.line-1] ? (patchedLines[item.line-1] ?? '').trim() : originalStatementText[item.sid];
    if (!canMap && originalLines[item.line-1]!==patchedLines[item.line-1]) ambiguous++;
    if (statementText[item.sid]===text) return;
    statementText[item.sid]=text;
    for (const prefix of ['stmt-','flow-stmt-']) { const row=document.getElementById(prefix+item.sid),code=row?.querySelector('code'); if (code) { if (text===originalStatementText[item.sid]) code.innerHTML=item.html; else code.textContent=text; } }
    const debugCode=debugSource.querySelector(`.debug-source-row[data-sid="${item.sid}"] .debug-code`); if (debugCode) { if (text===originalStatementText[item.sid]) debugCode.innerHTML=item.html; else debugCode.textContent=text; }
  });
  graphData.nodes.forEach(node => { if (node.statements) node.text=node.statements.map(sid => statementText[sid] || '').join('\\n'); });
  if (graph.initialized) graph.traceDirty=true;
  if (trace.initialized) renderTraceList();
  const modified=patchDraft.value!==patchOriginal.value, note=document.getElementById('patch-note');
  note.textContent=!modified?'Browser-only draft · current debug process is unchanged':!compatible?'Preview unavailable after adding/removing lines · download and re-analyze':ambiguous?'Some multi-statement lines remain original · CFG/XREF still use original analysis':'Source/Flow/Graph preview updated · CFG/XREF still use original analysis';
}
function persistPatch() { patchState.unsaved=false; try { if (patchDraft.value===patchOriginal.value) localStorage.removeItem(patchState.storageKey); else localStorage.setItem(patchState.storageKey,patchDraft.value); } catch (_) { patchState.unsaved=true; } applyPatchPreview(); updatePatchStatus(); }
function initPatch() {
  if (patchState.initialized) return; patchState.initialized=true; patchOriginal.value=originalSource;
  try { patchDraft.value=localStorage.getItem(patchState.storageKey) ?? originalSource; } catch (_) { patchDraft.value=originalSource; }
  patchDraft.addEventListener('input',persistPatch);
  patchDraft.addEventListener('keydown',event => {
    if (event.key==='Tab') { event.preventDefault(); const start=patchDraft.selectionStart,end=patchDraft.selectionEnd; patchDraft.setRangeText('  ',start,end,'end'); persistPatch(); }
    else if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase()==='s') { event.preventDefault(); downloadPatch(); }
  });
  const sync=(source,target) => { target.scrollTop=source.scrollTop; target.scrollLeft=source.scrollLeft; };
  patchOriginal.addEventListener('scroll',() => sync(patchOriginal,patchDraft)); patchDraft.addEventListener('scroll',() => sync(patchDraft,patchOriginal));
  document.getElementById('patch-save').addEventListener('click',downloadPatch);
  document.getElementById('patch-reset').addEventListener('click',() => { if (patchDraft.value!==patchOriginal.value && !confirm('Discard the browser patch draft?')) return; patchDraft.value=originalSource; persistPatch(); });
  document.getElementById('patch-copy').addEventListener('click',async () => { try { await navigator.clipboard.writeText(patchDraft.value); updatePatchStatus('Copied patched source'); setTimeout(updatePatchStatus,1200); } catch (_) { updatePatchStatus('Clipboard permission denied'); } });
  if (patchDraft.value!==patchOriginal.value) applyPatchPreview();
  updatePatchStatus();
}
function downloadPatch() {
  const blob=new Blob([patchDraft.value],{type:'text/x-lua;charset=utf-8'}),url=URL.createObjectURL(blob),link=document.createElement('a');
  link.href=url; link.download=patchFilename(); link.click(); setTimeout(() => URL.revokeObjectURL(url),1000); updatePatchStatus('Downloaded '+patchFilename()); setTimeout(updatePatchStatus,1400);
}

const traceSession = traceData || {events:[],console:[],stderr:[],exit_code:null};
const trace = {initialized:false,index:0,events:traceSession.events || [],lastLiveCount:0,polling:false,cursorLine:null,breakpoints:new Set(),liveSnapshot:null,liveEditable:false,waitingInput:false,approvalPending:null,exited:false};
const traceEvents=document.getElementById('trace-events'), debugInspector=document.getElementById('debug-inspector'), debugSource=document.getElementById('debug-source');
function eventSid(event) { return event?.sid || event?.statements?.[0] || null; }
function sourceRowsAtLine(line) { return [...debugSource.querySelectorAll(`.debug-source-row[data-line="${line}"]`)]; }
function selectDebugSource(row) {
  debugSource.querySelectorAll('.cursor').forEach(element => element.classList.remove('cursor'));
  row.classList.add('cursor'); trace.cursorLine=Number(row.dataset.line);
  document.getElementById('live-break-line').value=trace.cursorLine;
}
function renderDebugSource() {
  debugSource.textContent='';
  if (!statementInfo.length) { const empty=document.createElement('div'); empty.className='debug-empty'; empty.textContent='No source statements.'; debugSource.appendChild(empty); return; }
  statementInfo.forEach(item => {
    const row=document.createElement('div'); row.className='debug-source-row'; row.dataset.sid=item.sid; row.dataset.line=item.line;
    const breakpoint=document.createElement('button'); breakpoint.className='debug-breakpoint'; breakpoint.title=liveDebug?'Toggle breakpoint (F9)':'Breakpoints require a live debug session'; breakpoint.disabled=!liveDebug;
    const line=document.createElement('span'); line.className='debug-line'; line.textContent=item.line;
    const code=document.createElement('code'); code.className='debug-code'; if (statementText[item.sid]===originalStatementText[item.sid]) code.innerHTML=item.html; else code.textContent=statementText[item.sid];
    row.append(breakpoint,line,code);
    row.addEventListener('click',() => selectDebugSource(row));
    row.addEventListener('dblclick',event => { if (liveDebug && !event.target.closest('.debug-breakpoint')) toggleBreakpoint(item.line); });
    breakpoint.addEventListener('click',event => { event.stopPropagation(); selectDebugSource(row); toggleBreakpoint(item.line); });
    debugSource.appendChild(row);
  });
}
function snapshotText(snapshot) {
  if (!snapshot) return 'nil';
  if (snapshot.type==='string') return JSON.stringify(snapshot.value)+(snapshot.clipped?' …':'');
  if (snapshot.type==='number' || snapshot.type==='boolean' || snapshot.type==='nil') return String(snapshot.value ?? 'nil');
  if (snapshot.type==='function') return `function ${snapshot.name || '<anonymous>'} @ ${snapshot.source || '?'}:${snapshot.line ?? '?'}`;
  if (snapshot.type==='thread') return `thread (${snapshot.status || '?'})`;
  if (snapshot.type==='table') {
    if (snapshot.recursive) return '{<recursive>}'
    const entries=(snapshot.entries || []).map(entry => `[${snapshotText(entry.key)}] = ${snapshotText(entry.value)}`);
    return '{ '+entries.join(', ')+(snapshot.truncated ? ', …' : '')+' }';
  }
  return `<${snapshot.type || 'unknown'}>`;
}
function makePanel(title,wide=false) {
  const panel=document.createElement('section'); panel.className='inspect-panel'+(wide?' wide':'');
  const heading=document.createElement('div'); heading.className='inspect-title'; heading.textContent=title;
  const body=document.createElement('div'); body.className='inspect-body'; panel.append(heading,body); return {panel,body};
}
function renderValues(title,items,scope,allowEdit=false) {
  const section=makePanel(title);
  if (!items?.length) { const row=document.createElement('div'); row.className='value-row'; row.textContent='No values captured'; section.body.appendChild(row); }
  else items.forEach(item => {
    const editable=allowEdit && Number.isInteger(item.index) && (scope==='local' || scope==='upvalue');
    const row=document.createElement('div'); row.className='value-row'+(editable?' editable':'');
    const name=document.createElement('span'); name.className='value-name'; name.textContent=item.name;
    const value=document.createElement('span'); value.className='value-data'; value.textContent=snapshotText(item.value);
    row.append(name,value);
    if (editable) { const edit=document.createElement('button'); edit.className='value-edit'; edit.title=`Edit ${scope} ${item.name}`; edit.textContent='Edit'; edit.addEventListener('click',() => editPausedValue(scope,item)); row.appendChild(edit); }
    section.body.appendChild(row);
  });
  return section.panel;
}
function encodeUtf8Hex(text) { return [...new TextEncoder().encode(text)].map(byte => byte.toString(16).padStart(2,'0')).join(''); }
function editPausedValue(scope,item) {
  if (!trace.liveEditable) return;
  const expression=prompt(`Set ${scope} ${item.name} to a Lua literal/expression:`,snapshotText(item.value));
  if (expression===null || !expression.trim()) return;
  sendLiveCommand(`set${scope} ${item.index} lua ${encodeUtf8Hex(expression)}`);
}
function markTraceStatement(event) {
  document.querySelectorAll('.runtime-current').forEach(element => element.classList.remove('runtime-current'));
  debugSource.querySelectorAll('.current').forEach(element => element.classList.remove('current'));
  for (const sid of event?.statements || (event?.sid ? [event.sid] : [])) {
    for (const prefix of ['stmt-','flow-stmt-']) document.getElementById(prefix+sid)?.closest('.statement-unit')?.classList.add('runtime-current');
    debugSource.querySelector(`.debug-source-row[data-sid="${sid}"]`)?.classList.add('current');
  }
  if (!eventSid(event) && event?.line) sourceRowsAtLine(event.line).forEach(row => row.classList.add('current'));
  const current=debugSource.querySelector('.current');
  if (current && trace.cursorLine===null) selectDebugSource(current);
  if (current && activeView==='debug') current.scrollIntoView({block:'nearest'});
}
function renderTraceList() {
  traceEvents.textContent='';
  if (!trace.events.length) {
    const empty=document.createElement('div'); empty.className='debug-empty'; empty.textContent='No runtime trace loaded. Run luaRE with --trace --html to record execution.'; traceEvents.appendChild(empty); return;
  }
  const start=Math.max(0,Math.min(trace.index-100,trace.events.length-220));
  const end=Math.min(trace.events.length,start+220);
  for (let index=start; index<end; index++) {
    const event=trace.events[index], row=document.createElement('div'); row.className='trace-event'+(index===trace.index?' selected':''); row.dataset.index=index;
    const seq=document.createElement('span'); seq.className='trace-seq'; seq.textContent='#'+(event.seq ?? index+1);
    const kind=document.createElement('span'); kind.className='trace-kind'; kind.textContent=event.event || 'event';
    const location=document.createElement('span'); location.className='trace-location'; location.textContent=event.sid ? '@'+event.sid : event.line ? 'line '+event.line : '—';
    const code=document.createElement('span'); code.className='trace-code'; code.textContent=event.symbolic_source || event.pseudo_source || statementText[eventSid(event)] || event.message || event.function_name || event.target || '';
    row.append(seq,kind,location,code); row.addEventListener('click',() => selectTrace(index)); row.addEventListener('dblclick',showTraceSource); traceEvents.appendChild(row);
  }
  traceEvents.querySelector('.selected')?.scrollIntoView({block:'nearest'});
}
function renderTraceInspector(event) {
  debugInspector.textContent='';
  if (!event) { const empty=document.createElement('div'); empty.className='debug-empty'; empty.textContent='No event selected.'; debugInspector.appendChild(empty); return; }
  const grid=document.createElement('div'); grid.className='inspect-grid';
  const snapshot=liveDebug && trace.liveSnapshot ? trace.liveSnapshot : event, editable=liveDebug && trace.liveEditable;
  const state=document.createElement('div'); state.className='variables-state'+(editable?'':' readonly');
  state.textContent=trace.approvalPending ? 'Execution thread is suspended before a protected operation.' : editable ? `Current frame @ line ${snapshot?.line ?? '?'} · Locals and upvalues can be changed with Edit` : trace.waitingInput ? 'Target is waiting inside io.read(); submit program input before editing the next paused frame' : liveDebug ? 'Variables are read-only while the target is running or after it exits' : 'Recorded snapshots are read-only';
  grid.appendChild(state);
  if (event.event==='approval_required') {
    const panel=document.createElement('section'); panel.className='panel approval-panel';
    const title=document.createElement('h3'); title.textContent=`Approval required · ${event.capability || 'protected operation'}`;
    const call=document.createElement('div'); call.className='approval-call'; call.textContent=event.pseudo_source || event.callee || '';
    const effects=document.createElement('div'); effects.className='approval-effects'; effects.textContent='Direct effects:\\n'+JSON.stringify(event.effects || [],null,2);
    const actions=document.createElement('div'); actions.className='approval-actions';
    const deny=document.createElement('button'),approve=document.createElement('button'); deny.className='deny'; approve.className='approve'; deny.textContent='Deny'; approve.textContent='Allow once';
    const active=trace.approvalPending===event.request_id; deny.disabled=!active; approve.disabled=!active;
    deny.addEventListener('click',()=>sendLiveCommand('deny '+event.request_id)); approve.addEventListener('click',()=>sendLiveCommand('approve '+event.request_id));
    actions.append(deny,approve); panel.append(title,call,effects,actions); grid.appendChild(panel);
  }
  grid.append(renderValues(editable?'Current Locals · editable':'Locals',snapshot?.locals,'local',editable),renderValues(editable?'Current Upvalues · editable':'Upvalues',snapshot?.upvalues,'upvalue',editable));
  const meta=makePanel('Event',true), list=document.createElement('dl'); list.className='event-meta';
  [['Event',event.event],['Sequence',event.seq],['Request',event.request_id],['Capability',event.capability],['Callee',event.callee],['Symbolic source',event.symbolic_source],['Pseudo-source',event.pseudo_source],['Registers',event.registers ? JSON.stringify(event.registers) : null],['Decision',event.decision],['Statement',event.sid || event.statements?.join(', ')],['Source line',event.line],['Function',event.function_name],['Call depth',event.depth],['Message',event.message]].forEach(([key,value]) => {
    if (value===undefined || value===null) return; const dt=document.createElement('dt'),dd=document.createElement('dd'); dt.textContent=key; dd.textContent=String(value); list.append(dt,dd);
  });
  meta.body.appendChild(list); grid.appendChild(meta.panel);
  const stack=makePanel('Call Stack',true);
  if (!snapshot?.stack?.length) { const row=document.createElement('div'); row.className='stack-row'; row.textContent='No stack captured'; stack.body.appendChild(row); }
  else snapshot.stack.forEach((frame,index) => { const row=document.createElement('div'); row.className='stack-row'; const number=document.createElement('span'),name=document.createElement('span'),line=document.createElement('span'); number.textContent='#'+index; name.textContent=frame.name || '<anonymous>'; line.className='stack-line'; line.textContent='line '+frame.line; row.append(number,name,line); stack.body.appendChild(row); });
  grid.appendChild(stack.panel);
  const output=makePanel('Console / stderr',true), lines=[...(traceSession.console || []),...(traceSession.stderr || []).map(line => '[stderr] '+line)];
  if (!lines.length) { const row=document.createElement('div'); row.className='console-row'; row.textContent='No output'; output.body.appendChild(row); }
  else lines.forEach(text => { const row=document.createElement('div'); row.className='console-row'; row.textContent=text; output.body.appendChild(row); });
  grid.appendChild(output.panel); debugInspector.appendChild(grid);
}
function selectTrace(index) {
  if (!trace.events.length) return; trace.index=Math.max(0,Math.min(index,trace.events.length-1)); const event=trace.events[trace.index];
  document.getElementById('trace-position').textContent=`${trace.index+1} / ${trace.events.length}`;
  document.getElementById('trace-prev').disabled=trace.index===0; document.getElementById('trace-first').disabled=trace.index===0;
  document.getElementById('trace-next').disabled=trace.index===trace.events.length-1; document.getElementById('trace-last').disabled=trace.index===trace.events.length-1;
  renderTraceList(); renderTraceInspector(event); markTraceStatement(event);
}
function initTrace() {
  if (trace.initialized) return; trace.initialized=true;
  renderDebugSource();
  const lines=trace.events.filter(event => event.event==='line').length;
  document.getElementById('trace-summary').textContent=(traceData || liveDebug) ? `${lines} line events · ${liveDebug ? 'live session' : 'exit '+(traceSession.exit_code ?? 'timeout')}` : 'No trace loaded';
  selectTrace(trace.events.findIndex(event => event.event==='line') >= 0 ? trace.events.findIndex(event => event.event==='line') : 0);
  if (!trace.events.length) { renderTraceList(); renderTraceInspector(null); ['trace-first','trace-prev','trace-next','trace-last','trace-source'].forEach(id => document.getElementById(id).disabled=true); }
  if (liveDebug) { document.querySelectorAll('.live-only').forEach(element => element.hidden=false); pollLiveState(); }
}
function showTraceSource() {
  const sid=eventSid(trace.events[trace.index]); if (!sid) return; historyStack.push({view:'debug',top:0}); switchView('source');
  requestAnimationFrame(() => document.getElementById('stmt-'+sid)?.scrollIntoView({behavior:'smooth',block:'center'}));
}
document.getElementById('trace-first').addEventListener('click',() => selectTrace(0));
document.getElementById('trace-prev').addEventListener('click',() => selectTrace(trace.index-1));
document.getElementById('trace-next').addEventListener('click',() => selectTrace(trace.index+1));
document.getElementById('trace-last').addEventListener('click',() => selectTrace(trace.events.length-1));
document.getElementById('trace-source').addEventListener('click',showTraceSource);
document.addEventListener('keydown',event => { if (activeView==='debug' && event.key==='ArrowUp') { event.preventDefault(); selectTrace(trace.index-1); } else if (activeView==='debug' && event.key==='ArrowDown') { event.preventDefault(); selectTrace(trace.index+1); } });

function setLiveControls(running,exited,waitingInput=false) {
  ['live-step','live-over','live-out','live-runto','live-continue','live-break'].forEach(id => document.getElementById(id).disabled=running || exited);
  if (waitingInput) ['live-step','live-over','live-out','live-runto','live-continue','live-break'].forEach(id => document.getElementById(id).disabled=true);
  document.getElementById('live-break-line').disabled=running || exited;
  document.getElementById('live-input').disabled=!waitingInput || exited;
  document.getElementById('live-input-send').disabled=!waitingInput || exited;
  document.getElementById('live-restart').disabled=running;
  document.getElementById('live-status').textContent=exited ? 'Exited' : waitingInput ? 'Waiting for input' : running ? 'Running…' : 'Paused';
}
async function pollLiveState() {
  if (!liveDebug || trace.polling) return; trace.polling=true;
  try {
    const response=await fetch('/api/state',{cache:'no-store'}), state=await response.json();
    traceSession.events=state.events || []; traceSession.console=state.console || []; traceSession.stderr=state.stderr || []; trace.events=traceSession.events;
    const notStarted=!!state.not_started,exited=state.process_exit!==null || state.current?.event==='session_end' || state.current?.event==='error',waitingInput=!state.running && state.current?.event==='input_request',approvalPending=!state.running && state.current?.event==='approval_required' ? state.current.request_id : null;
    trace.liveSnapshot=state.last_pause || trace.liveSnapshot; trace.waitingInput=waitingInput; trace.approvalPending=approvalPending; trace.exited=exited; trace.liveEditable=!state.running && !waitingInput && !approvalPending && !exited && !!trace.liveSnapshot;
    const changed=trace.events.length!==trace.lastLiveCount; trace.lastLiveCount=trace.events.length;
    if (changed && trace.events.length) selectTrace(trace.events.length-1);
    else if (!trace.events.length) { renderTraceList(); renderTraceInspector(null); }
    else renderTraceInspector(trace.events[trace.index]);
    setLiveControls(state.running || !!approvalPending,exited,waitingInput);
    if (notStarted) document.getElementById('live-status').textContent='Not started';
    if (waitingInput && document.activeElement!==document.getElementById('live-input')) document.getElementById('live-input').focus();
    if (state.error) document.getElementById('live-status').textContent=state.error;
    const lines=trace.events.filter(event => event.event==='line').length; document.getElementById('trace-summary').textContent=`${lines} line events · ${state.running?'running':approvalPending?'approval required':exited?'stopped':'paused'}`;
  } catch (error) {
    document.getElementById('live-status').textContent='Disconnected';
  } finally {
    trace.polling=false; setTimeout(pollLiveState,250);
  }
}
async function sendLiveCommand(command) {
  if (!liveDebug) return; trace.liveEditable=false; renderTraceInspector(trace.events[trace.index]); setLiveControls(true,false);
  try {
    const response=await fetch('/api/command',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({command,digest:sourceDigest})});
    if (!response.ok) { const result=await response.json(); throw new Error(result.error || 'command rejected'); }
    return true;
  } catch (error) {
    document.getElementById('live-status').textContent=error.message;
    return false;
  }
}
async function toggleBreakpoint(line=trace.cursorLine) {
  if (!liveDebug || !line) return;
  const enabled=!trace.breakpoints.has(line), command=(enabled?'break ':'clear ')+line;
  if (!await sendLiveCommand(command)) return;
  if (enabled) trace.breakpoints.add(line); else trace.breakpoints.delete(line);
  sourceRowsAtLine(line).forEach(row => row.classList.toggle('has-breakpoint',enabled));
}
function runToCursor() { if (trace.cursorLine) sendLiveCommand('runto '+trace.cursorLine); }
function restartDebug() {
  if (appMode && !confirm('Start the Lua 5.3 debugger? This executes the opened snapshot. Only run trusted code.')) return;
  trace.liveSnapshot=null; trace.liveEditable=false; trace.waitingInput=false; trace.exited=false; trace.lastLiveCount=0;
  sendLiveCommand('restart');
}
function sendProgramInput() {
  const field=document.getElementById('live-input'), encoded=encodeUtf8Hex(field.value);
  sendLiveCommand('input '+(encoded || '-')); field.value='';
}
document.getElementById('live-restart').addEventListener('click',restartDebug);
document.getElementById('live-step').addEventListener('click',() => sendLiveCommand('step'));
document.getElementById('live-over').addEventListener('click',() => sendLiveCommand('over'));
document.getElementById('live-out').addEventListener('click',() => sendLiveCommand('out'));
document.getElementById('live-runto').addEventListener('click',runToCursor);
document.getElementById('live-continue').addEventListener('click',() => sendLiveCommand('continue'));
document.getElementById('live-break').addEventListener('click',() => { const line=document.getElementById('live-break-line').valueAsNumber; if (line>0) toggleBreakpoint(line); });
document.getElementById('live-input-send').addEventListener('click',sendProgramInput);
document.getElementById('live-input').addEventListener('keydown',event => { if (event.key==='Enter') { event.preventDefault(); sendProgramInput(); } });
document.addEventListener('keydown',event => {
  if (!liveDebug || /INPUT|TEXTAREA|SELECT/.test(event.target.tagName)) return;
  const command=event.key==='F2'?'restart':event.key==='F7'?'step':event.key==='F8'?'over':event.key==='F5'?'continue':event.key==='F4'?'runto':event.key==='F9'?'breakpoint':(event.shiftKey&&event.key==='F11')?'out':null;
  if (!command) return; event.preventDefault(); if (activeView!=='debug') switchView('debug');
  if (command==='restart') restartDebug(); else if (command==='runto') runToCursor(); else if (command==='breakpoint') toggleBreakpoint(); else sendLiveCommand(command);
});

const graph = {initialized:false,scale:1,panX:30,panY:30,page:0,pageSize:36,scopeNodes:[],positions:new Map(),visibleNodes:[],visibleEdges:[],drag:null,pan:null};
const viewport=document.getElementById('graph-view'), world=document.getElementById('graph-world');
const nodesLayer=document.getElementById('graph-nodes'), edgeSvg=document.getElementById('graph-edges');
const scopeSelect=document.getElementById('scope-select');
function numericId(id) { return parseInt(id.slice(2),16); }
function edgeClass(label) { return label.startsWith('call ') ? 'call' : label.replace(/[^a-z]/gi,'-').toLowerCase(); }

const statementLines=new Map(statementInfo.map(s=>[s.sid,s.line]));
const observedLines=new Set(), observedSteps=new Map();
function initGraph() {
  if (graph.initialized) return; graph.initialized=true;
  const scopes=[...new Set(graphData.nodes.map(node => node.scope))].sort((a,b) => a==='<main>'?-1:b==='<main>'?1:a.localeCompare(b));
  [{value:'<main>',label:'Main'},{value:'*',label:'All scopes'},...scopes.filter(scope => scope!=='<main>').map(scope => ({value:scope,label:scope}))]
    .forEach(item => { const option=document.createElement('option'); option.value=item.value; option.textContent=item.label; scopeSelect.appendChild(option); });
  scopeSelect.value='<main>';
  if (__STATIC_PREVIEW__) {
    const sizes=new Map();
    for(const n of graphData.nodes) sizes.set(n.scope,(sizes.get(n.scope)||0)+1);
    if(sizes.size) scopeSelect.value=[...sizes].sort((a,b)=>b[1]-a[1])[0][0];
  }
  scopeSelect.addEventListener('change',() => { graph.page=0; rebuildGraph(); }); rebuildGraph();
}
function rebuildGraph() {
  const scope=scopeSelect.value;
  graph.scopeNodes=graphData.nodes.filter(node => scope==='*' || node.scope===scope).sort((a,b) => numericId(a.id)-numericId(b.id));
  const pageCount=Math.max(1,Math.ceil(graph.scopeNodes.length/graph.pageSize)); graph.page=Math.max(0,Math.min(graph.page,pageCount-1));
  const pageStart=graph.page*graph.pageSize, pageEnd=Math.min(pageStart+graph.pageSize,graph.scopeNodes.length);
  graph.visibleNodes=graph.scopeNodes.slice(pageStart,pageEnd);
  const ids=new Set(graph.visibleNodes.map(node => node.id));
  graph.visibleEdges=graphData.edges.filter(edge => ids.has(edge.from) && ids.has(edge.to));
  graph.positions.clear(); renderGraphNodes(); layoutGraph(); drawEdges();
  document.getElementById('graph-page').textContent=`${graph.page+1} / ${pageCount}`;
  document.getElementById('graph-prev').disabled=graph.page===0;
  document.getElementById('graph-next').disabled=graph.page>=pageCount-1;
  const range=graph.scopeNodes.length ? `${pageStart+1}–${pageEnd} / ${graph.scopeNodes.length}` : '0 / 0';
  document.getElementById('graph-status').textContent=`${range} nodes · ${graph.visibleEdges.length} edges`;
  requestAnimationFrame(fitGraph);
}
function layoutGraph() {
  const depth=new Map(graph.visibleNodes.map(node => [node.id,0]));
  const outgoing=new Map(graph.visibleNodes.map(node => [node.id,[]]));
  graph.visibleEdges.forEach(edge => outgoing.get(edge.from)?.push(edge));
  graph.visibleNodes.forEach(node => (outgoing.get(node.id)||[]).forEach(edge => {
    if (numericId(edge.to)>numericId(edge.from)) depth.set(edge.to,Math.max(depth.get(edge.to),depth.get(edge.from)+1));
  }));
  const rows=new Map();
  graph.visibleNodes.forEach(node => { const rank=depth.get(node.id); if (!rows.has(rank)) rows.set(rank,[]); rows.get(rank).push(node); });
  // Size each rank from rendered text, including wrapped and multi-statement blocks.
  const elements=new Map([...nodesLayer.children].map(el=>[el.dataset.id,el]));
  let y=40;
  for (const [,nodes] of [...rows.entries()].sort((a,b)=>a[0]-b[0])) {
    let h=0;
    nodes.forEach((node,column)=>{
      const x=40+(column-(nodes.length-1)/2)*348;
      const el=elements.get(node.id);
      h=Math.max(h,el.offsetHeight);
      graph.positions.set(node.id,{x,y});
      el.style.transform='translate('+x+'px,'+y+'px)';
    });
    y+=h+62;
  }
}
function renderGraphNodes() {
  nodesLayer.textContent=''; const controls=new Set(['if','elseif','else','while','for','repeat','until']);
  graph.visibleNodes.forEach(node => {
    const element=document.createElement('div');
    element.className='graph-node'+(controls.has(node.kind)?' control':'')+(node.kind==='terminal'?' terminal':''); element.dataset.id=node.id;
    const coverage=typeof Overview==='undefined'?null:Overview.block(node);
    const seen=coverage?coverage.visited:node.statements.some(sid=>observedLines.has(statementLines.get(sid)));
    element.classList.toggle('observed',seen);
    if (seen) {
      const lines=[...new Set(node.statements.map(sid=>statementLines.get(sid)))].filter(n=>observedSteps.has(n));
      element.title=lines.map(n=>'L'+n+' · '+observedSteps.get(n)+' VM steps on this source line').join(' / ');
    }
    const head=document.createElement('div'); head.className='node-head';
    const anchor=document.createElement('span'); anchor.textContent='@'+node.id;
    if(coverage){anchor.textContent=coverage.label;anchor.title='@'+node.id;}
    const line=document.createElement('span'); line.className='node-line'; line.textContent='src:'+node.line+(node.end_line!==node.line?'–'+node.end_line:''); head.append(anchor,line);
    const code=document.createElement('div'); code.className='node-code'; code.textContent=node.text; element.append(head,code);
    element.addEventListener('pointerdown',startNodeDrag); nodesLayer.appendChild(element);
  });
}
function drawEdges() {
  edgeSvg.querySelectorAll('.graph-edge,.edge-label').forEach(element => element.remove());
  const byId=new Map([...nodesLayer.children].map(element => [element.dataset.id,element])), ns='http://www.w3.org/2000/svg';
  graph.visibleEdges.forEach(edge => {
    const source=byId.get(edge.from), target=byId.get(edge.to); if (!source || !target) return;
    const a=graph.positions.get(edge.from), b=graph.positions.get(edge.to);
    const sx=a.x+source.offsetWidth/2, sy=a.y+source.offsetHeight, tx=b.x+target.offsetWidth/2, ty=b.y;
    const bend=Math.max(20,Math.abs(ty-sy)*.45), path=document.createElementNS(ns,'path');
    path.setAttribute('d',`M ${sx} ${sy} C ${sx} ${sy+bend}, ${tx} ${ty-bend}, ${tx} ${ty}`); path.setAttribute('class','graph-edge '+edgeClass(edge.label)); edgeSvg.appendChild(path);
    const label=document.createElementNS(ns,'text'); label.setAttribute('x',String((sx+tx)/2+5)); label.setAttribute('y',String((sy+ty)/2-5));
    if (ty<=sy) {
      const side=Math.max(a.x+source.offsetWidth,b.x+target.offsetWidth)+30;
      const midY=(b.y+target.offsetHeight/2);
      path.setAttribute('d','M '+sx+' '+sy+' v18 H'+side+' V'+midY+' H'+(b.x+target.offsetWidth));
      label.setAttribute('x',side+4);label.setAttribute('y',(sy+midY)/2);
    }
    label.setAttribute('class','edge-label'); label.textContent=edge.label; edgeSvg.appendChild(label);
    if(typeof Overview!=='undefined')label.textContent+=Overview.edge(edge);
  });
}
function applyTransform() { world.style.transform=`translate(${graph.panX}px,${graph.panY}px) scale(${graph.scale})`; }
function setZoom(next,clientX=viewport.clientWidth/2,clientY=viewport.clientHeight/2) {
  next=Math.max(.15,Math.min(2.5,next)); const rect=viewport.getBoundingClientRect(), x=clientX-rect.left, y=clientY-rect.top;
  const wx=(x-graph.panX)/graph.scale, wy=(y-graph.panY)/graph.scale; graph.panX=x-wx*next; graph.panY=y-wy*next; graph.scale=next; applyTransform();
}
function fitGraph() {
  if (!graph.visibleNodes.length) return; const elements=[...nodesLayer.children];
  const bounds=elements.reduce((box,element) => { const p=graph.positions.get(element.dataset.id); return {minX:Math.min(box.minX,p.x),minY:Math.min(box.minY,p.y),maxX:Math.max(box.maxX,p.x+element.offsetWidth),maxY:Math.max(box.maxY,p.y+element.offsetHeight)}; },{minX:Infinity,minY:Infinity,maxX:-Infinity,maxY:-Infinity});
  const padding=80,width=bounds.maxX-bounds.minX,height=bounds.maxY-bounds.minY;
  graph.scale=Math.max(.15,Math.min(1.25,(viewport.clientWidth-padding*2)/width,(viewport.clientHeight-padding*2)/height));
  graph.panX=(viewport.clientWidth-width*graph.scale)/2-bounds.minX*graph.scale; graph.panY=(viewport.clientHeight-height*graph.scale)/2-bounds.minY*graph.scale; applyTransform();
}
function startNodeDrag(event) {
  event.stopPropagation(); const element=event.currentTarget,id=element.dataset.id,position=graph.positions.get(id);
  graph.drag={element,id,startX:event.clientX,startY:event.clientY,x:position.x,y:position.y,moved:false}; element.setPointerCapture(event.pointerId);
  element.addEventListener('pointermove',moveNode); element.addEventListener('pointerup',endNodeDrag,{once:true});
}
function moveNode(event) {
  if (!graph.drag) return; const dx=(event.clientX-graph.drag.startX)/graph.scale,dy=(event.clientY-graph.drag.startY)/graph.scale;
  graph.drag.moved ||= Math.abs(dx)+Math.abs(dy)>4; const position={x:graph.drag.x+dx,y:graph.drag.y+dy}; graph.positions.set(graph.drag.id,position);
  graph.drag.element.style.transform=`translate(${position.x}px,${position.y}px)`; drawEdges();
}
function endNodeDrag() {
  const drag=graph.drag; if (!drag) return; drag.element.removeEventListener('pointermove',moveNode); graph.drag=null;
  if (!drag.moved) { historyStack.push({view:'graph',top:0}); switchView('source'); requestAnimationFrame(() => document.getElementById('stmt-'+drag.id)?.scrollIntoView({block:'center'})); }
}
viewport.addEventListener('pointerdown',event => { if (event.target.closest('.graph-node') || event.target.closest('#graph-tools')) return; graph.pan={x:event.clientX,y:event.clientY,panX:graph.panX,panY:graph.panY}; viewport.setPointerCapture(event.pointerId); });
viewport.addEventListener('pointermove',event => { if (!graph.pan) return; graph.panX=graph.pan.panX+event.clientX-graph.pan.x; graph.panY=graph.pan.panY+event.clientY-graph.pan.y; applyTransform(); });
viewport.addEventListener('pointerup',() => { graph.pan=null; });
viewport.addEventListener('wheel',event => { event.preventDefault(); setZoom(graph.scale*(event.deltaY<0?1.12:.89),event.clientX,event.clientY); },{passive:false});
document.getElementById('zoom-in').addEventListener('click',() => setZoom(graph.scale*1.2));
document.getElementById('zoom-out').addEventListener('click',() => setZoom(graph.scale/1.2));
document.getElementById('graph-prev').addEventListener('click',() => { if (graph.page>0) { graph.page--; rebuildGraph(); } });
document.getElementById('graph-next').addEventListener('click',() => { if ((graph.page+1)*graph.pageSize<graph.scopeNodes.length) { graph.page++; rebuildGraph(); } });
document.getElementById('fit-graph').addEventListener('click',fitGraph);
document.getElementById('reset-graph').addEventListener('click',rebuildGraph);
initPatch();
if (liveDebug && !appMode) switchView('debug');
if (__STATIC_PREVIEW__) {
  document.querySelectorAll('.tab[data-view="patch"], .tab[data-view="debug"], .tab[data-view="logger"]').forEach(t=>t.hidden=true);
  requestAnimationFrame(()=>switchView('graph'));
}
</script></body></html>'''
    # One pass prevents tokens in filenames and guest text from expanding as markup.
    fields = {
        "__TITLE__": html.escape(title),
        "__SOURCE_ROWS__": "".join(source_rows),
        "__FLOW_ROWS__": "".join(runtime_rows),
        "__SYMBOL_MAP__": symbol_map,
        "__CFG_JSON__": cfg_json,
        "__XREF_JSON__": xref_json,
        "__TRACE_JSON__": trace_json,
        "__STATEMENT_INFO_JSON__": statement_info_json,
        "__SOURCE_TEXT_JSON__": source_text_json,
        "__SOURCE_NAME_JSON__": source_name_json,
        "__SOURCE_DIGEST_JSON__": source_digest_json,
        "__LIVE_DEBUG__": live_debug_json,
        "__ANALYSIS_CONTEXT__": script_json(context),
        "__APP_MODE__": app_mode_json,
        "__SHARED_FLOW__": "true" if shared_flow else "false",
        "__STATIC_PREVIEW__": "true" if static_preview else "false",
        "__PROJECT_JSON__": project_json,
    }
    return re.sub(r"__[A-Z_]+__", lambda m: fields.get(m[0], m[0]), enhance_workspace(page))


def collect_trace(
    inp: Path,
    stmts: list[Statement],
    lua_executable: str = "lua",
    timeout: float = 10.0,
    max_events: int = 20000,
    script_args: list[str] | None = None,
) -> dict:
    """Execute a Lua file under the trace hook and map line events to @ anchors.

    This intentionally runs in a separate process but is not a security
    sandbox. Callers should use an OS/container sandbox for untrusted input.
    """
    runner = Path(__file__).with_name("luare_trace.lua").resolve()
    target = inp.resolve()
    command = [lua_executable, str(runner), str(target), str(max_events), *(script_args or [])]
    timed_out = False
    try:
        completed = subprocess.run(
            command,
            cwd=str(inp.parent.resolve()),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        stdout = completed.stdout
        stderr = completed.stderr
        exit_code = completed.returncode
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        stdout = exc.stdout.decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr = exc.stderr.decode("utf-8", "replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        exit_code = None

    line_map: dict[int, list[str]] = {}
    for st in stmts:
        if st.kind != "comment":
            line_map.setdefault(st.src_line, []).append(st.sid)

    prefix = "@@LUARE@@"
    events = []
    console = []
    malformed = []
    for line in stdout.splitlines():
        marker = line.find(prefix)
        if marker < 0:
            console.append(line)
            continue
        if marker:
            console.append(line[:marker])
        try:
            event = json.loads(line[marker + len(prefix):])
        except json.JSONDecodeError:
            malformed.append(line[marker + len(prefix):])
            continue
        source_line = event.get("line")
        candidates = line_map.get(source_line, []) if isinstance(source_line, int) else []
        if candidates:
            event["statement_count"] = len(candidates)
            event["statements"] = candidates[:MAX_EVENT_STATEMENTS]
            if len(candidates) > MAX_EVENT_STATEMENTS:
                event["statements_truncated"] = True
            if len(candidates) == 1:
                event["sid"] = candidates[0]
        events.append(event)

    if timed_out:
        events.append({"event": "timeout", "message": f"execution exceeded {timeout:g}s"})
    return {
        "version": 1,
        "target": str(target),
        "lua": lua_executable,
        "timeout": timeout,
        "max_events": max_events,
        "exit_code": exit_code,
        "timed_out": timed_out,
        "events": events,
        "console": console,
        "stderr": stderr.splitlines(),
        "malformed_events": malformed,
    }


class SymbolicRuntime:
    """Shadow-register expression recovery for patched-VM instruction events."""

    MAX_EXPRESSION = 768

    def __init__(self):
        self.frames: dict[tuple, dict[int, dict]] = {}
        self.nodes: list[dict] = []
        self.partial = False

    @staticmethod
    def literal(value) -> str:
        if value is None:
            return "nil"
        if value is True:
            return "true"
        if value is False:
            return "false"
        if isinstance(value, str):
            if value.startswith("<") and value.endswith(">"):
                return value
            return json.dumps(value, ensure_ascii=False)
        return str(value)

    @classmethod
    def bounded(cls, expression: str) -> str:
        if len(expression) <= cls.MAX_EXPRESSION:
            return expression
        return expression[: cls.MAX_EXPRESSION - 18] + "...<truncated>"

    def enrich(self, event: dict) -> dict:
        if event.get("event") != "vm_instruction":
            return event
        frame_id = (event.get("thread"), str(event.get("frame", "default")))
        if event.get("pc") == 0:
            self.frames.pop(frame_id, None)
        if len(self.frames) >= 256 and frame_id not in self.frames:
            self.frames.pop(next(iter(self.frames)))
            self.partial = True
        shadow = self.frames.setdefault(frame_id, {})
        operands = event.get("operands") or {}
        registers = event.get("registers") or {}
        a, b, c = (int(operands.get(name, 0)) for name in ("A", "B", "C"))
        if not (0 <= a <= 255 and 0 <= b <= 511 and 0 <= c <= 511):
            shadow.clear()
            event["symbolic_kind"] = "unknown"
            return event
        opcode = event.get("opcode")
        statement = event.get("pseudo_source") or opcode or "instruction"
        observations = []
        created = []

        def node(kind, text, deps=(), **fields):
            item = dict(id=None, kind=kind, text=self.bounded(text), op=opcode,
                        deps=[v["id"] for v in deps], pc=event.get("pc"), **fields)
            if any(v["kind"] in {"unknown", "partial", "conflicting"} for v in deps):
                item["kind"] = "partial"
            if len(self.nodes) < 8192:
                item["id"] = len(self.nodes)
                self.nodes.append(item)
                created.append(item)
            else:
                item["kind"] = "partial"
                self.partial = True
            return item

        def reg(i, key=None):
            if i not in shadow:
                shadow[i] = node("observed" if key in registers else "unknown", f"R{i}")
            v = shadow[i]
            if key in registers:
                value = registers[key]
                old = v.get("observed", v.get("constant", value))
                if type(old) is not type(value) or old != value:
                    v["kind"] = "conflicting"
                v["observed"] = value
                observations.append(dict(id=v["id"], value=value, kind=v["kind"]))
            return v

        def constant(record, key):
            if key not in record:
                return node("unknown", "?")
            value = record[key]
            return node("constant", self.literal(value), constant=value)

        def arg(i, label):
            key = label + "_value"
            return constant(registers, key) if operands.get(label + "_constant") else reg(i, key)

        def bind(index, value):
            shadow[index] = value
            value["register"] = index

        binary = {"ADD": "+", "SUB": "-", "MUL": "*", "DIV": "/", "IDIV": "//",
                  "MOD": "%", "POW": "^", "BAND": "&", "BOR": "|", "BXOR": "~",
                  "SHL": "<<", "SHR": ">>", "EQ": "==", "LT": "<", "LE": "<="}
        unary = {"UNM": "-", "BNOT": "~", "NOT": "not ", "LEN": "#"}
        result = None
        if opcode == "LOADK":
            result = constant(event, "constant")
        elif opcode == "LOADBOOL":
            result = constant({"v": bool(b)}, "v")
        elif opcode == "LOADNIL":
            for i in range(a, min(256, a+b+1)):
                bind(i, constant({"v": None}, "v"))
            result = shadow[a]
        elif opcode == "MOVE":
            source = reg(b, "B_value")
            result = node("expression", source["text"], [source])
        elif opcode == "VARARG":
            if not b:
                for i in [r for r in shadow if r >= a]:
                    del shadow[i]
            for i in range(max(1, b-1) if b != 1 else 0):
                bind(a+i, node("input", f"select({i+1}, ...)", index=i))
            if b != 1:
                result = shadow[a]
        elif opcode == "NEWTABLE":
            result = node("expression", "{}")
        elif opcode == "GETUPVAL":
            result = node("expression", f"U{b}")
        elif opcode in {"GETTABUP", "GETTABLE"}:
            base = reg(b, "B_value") if opcode == "GETTABLE" else node("expression", f"U{b}")
            key = arg(c, "C")
            result = node("expression", f"{base['text']}[{key['text']}]", [base, key])
        elif opcode in binary:
            x, y = arg(b, "B"), arg(c, "C")
            value = node("expression", f"({x['text']} {binary[opcode]} {y['text']})", [x, y])
            if opcode in {"EQ", "LT", "LE"}:
                statement = "test " + value["text"]
            else:
                result = value
        elif opcode == "CONCAT":
            items = [reg(i) for i in range(b, c+1)]
            result = node("expression", " .. ".join(v["text"] for v in items), items)
        elif opcode in unary:
            x = reg(b, "B_value")
            result = node("expression", f"{unary[opcode]}({x['text']})", [x])
        elif opcode in {"CALL", "TAILCALL"}:
            fn = reg(a, "A_value")
            args = [reg(i) for i in range(a+1, a+b)]
            text = ", ".join(x["text"] for x in args) if b else "..."
            call = node("modeled" if event.get("modeled") else "expression",
                        f"{fn['text']}({text})", [fn, *args], arity=c-1 if c else None)
            for i in [r for r in shadow if r >= a]:
                del shadow[i]
            if opcode == "TAILCALL":
                statement = "return " + call["text"]
            elif c == 1:
                statement = call["text"]
            else:
                result = call
                for i in range(1, c-1):
                    bind(a+i, node("expression", f"result({call['id']}, {i+1})", [call]))
        elif opcode in {"SETTABLE", "SETTABUP"}:
            base = reg(a, "A_value") if opcode == "SETTABLE" else node("expression", f"U{a}")
            key, value = arg(b, "B"), arg(c, "C")
            statement = f"{base['text']}[{key['text']}] := {value['text']}"
            node("effect", statement, [base, key, value])
        elif opcode == "RETURN":
            items = [reg(i, "A_value" if i == a else None) for i in range(a, a+b-1)]
            statement = "return " + (", ".join(v["text"] for v in items) if b else "...")
            node("effect" if b else "partial", statement, items)
        elif opcode not in {"JMP", "TEST", "SETUPVAL", "SETLIST", "EXTRAARG"}:
            # A writer with an uncertain output range kills old definitions.
            if opcode in {"TFORCALL", "TFORLOOP", "FORLOOP", "FORPREP", "SELF"}:
                for i in [r for r in shadow if r >= a]:
                    del shadow[i]
            result = node("unknown", f"R{a}")
        if result is not None:
            bind(a, result)
            statement = f"R{a} := {result['text']}"
            event["symbolic_id"] = result["id"]
            event["symbolic_kind"] = result["kind"]
        if created:
            event["definitions"] = [{k: v for k, v in item.items() if k != "text"} for item in created]
        if observations:
            event["observations"] = observations
        if self.partial:
            event["symbolic_partial"] = True
        event["symbolic_source"] = self.bounded(statement)
        return event


class LiveDebugger:
    """Line-oriented controller for the Lua hook runner's live mode."""

    def __init__(
        self,
        inp: Path,
        stmts: list[Statement],
        lua_executable: str = "lua",
        max_events: int = 20000,
        script_args: list[str] | None = None,
        guard: bool = False,
        vm_trace: bool = False,
        working_directory: Path | None = None,
        event_history_limit: int | None = None,
        logger_profile: str | None = None,
        snapshot: bytes | None = None,
        snapshot_directory: Path | None = None,
    ):
        self.inp = inp.resolve()
        self.lua_executable = lua_executable
        self.max_events = max_events
        self.script_args = list(script_args or [])
        self.guard = guard
        self.vm_trace = vm_trace
        self.working_directory = working_directory.resolve() if working_directory else self.inp.parent
        self.event_history_limit = event_history_limit
        self.logger_profile = logger_profile
        self.snapshot = snapshot
        self.snapshot_directory = snapshot_directory
        self.runner = Path(__file__).with_name("luare_trace.lua").resolve()
        self.line_map: dict[int, list[str]] = {}
        for st in stmts:
            if st.kind != "comment":
                self.line_map.setdefault(st.src_line, []).append(st.sid)
        self._spawn()

    def _spawn(self) -> None:
        self.events: list[dict] = []
        self.artifacts: list[dict] = []
        self._event_sequence = 0
        self.console: list[str] = []
        self.symbolic = SymbolicRuntime()
        runner_args = [self.lua_executable, str(self.runner), str(self.inp), str(self.max_events), "--luare-live"]
        if self.guard:
            runner_args.append("--luare-guard")
        runner_args.extend(self.script_args)
        child_env = os.environ.copy()
        for key in ("LUARE_SNAPSHOT_PATH","LUARE_VM_TRACE","LUARE_VM_SOURCE","LUARE_LOGGER_PROFILE"):
            child_env.pop(key,None)
        if self.snapshot is not None:
            import tempfile
            if self.snapshot_directory is None:
                raise ValueError("missing snapshot directory")
            with tempfile.NamedTemporaryFile(dir=self.snapshot_directory,suffix=".lua",delete=False) as stream:
                stream.write(self.snapshot)
                child_env["LUARE_SNAPSHOT_PATH"]=stream.name
        if self.vm_trace:
            child_env["LUARE_VM_TRACE"] = "1"
            child_env["LUARE_VM_SOURCE"] = "@" + str(self.inp)
        if self.logger_profile:
            child_env["LUARE_LOGGER_PROFILE"] = self.logger_profile
        self.process = subprocess.Popen(
            runner_args,
            cwd=str(self.working_directory),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=child_env,
        )

    def restart(self) -> None:
        """Replace the completed/paused target with a fresh process."""
        self.close()
        self._spawn()

    def _map_event(self, event: dict) -> dict:
        event = self.symbolic.enrich(event)
        source_line = event.get("line")
        candidates = self.line_map.get(source_line, []) if isinstance(source_line, int) else []
        if candidates:
            event["statement_count"] = len(candidates)
            event["statements"] = candidates[:MAX_EVENT_STATEMENTS]
            if len(candidates) > MAX_EVENT_STATEMENTS:
                event["statements_truncated"] = True
            if len(candidates) == 1:
                event["sid"] = candidates[0]
        return event

    @staticmethod
    def _logged_literal(value, kind):
        if kind == "string" and isinstance(value, str):
            return '"' + ''.join(("\\" + c if c in '"\\' else "\\%03d" % ord(c)
                                  if ord(c) < 32 else c) for c in value) + '"'
        if value is None:
            return "nil"
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, (int, float)):
            return str(value)
        return "nil --[[opaque value]]"

    def _append_event(self, event: dict) -> None:
        if event.get("behavior_kind") == "global_write" and "key_type" in event:
            key = self._logged_literal(event.get("key"), event["key_type"])
            value = self._logged_literal(event.get("value"), event.get("value_type"))
            event["behavior_source"] = f"_ENV[{key}] = {value}"
        self._event_sequence += 1
        event["seq"] = self._event_sequence
        self.events.append(event)
        if event.get("event") == "decoded_chunk":
            self.artifacts.append(event)
        if self.event_history_limit and len(self.events) > self.event_history_limit + 1000:
            del self.events[:1000]

    def read_until_stop(self, acknowledgements: set[str] | None = None) -> dict:
        prefix = "@@LUARE@@"
        vm_prefix = "@@LUARE_VM@@"
        acknowledgements = acknowledgements or set()
        assert self.process.stdout is not None
        while True:
            if self.logger_profile and len(self.console) >= 1024:
                del self.console[:512]
            line = self.process.stdout.readline()
            if line == "":
                return {"event": "process_exit", "exit_code": self.process.poll()}
            line = line.rstrip("\r\n")
            if line.startswith(vm_prefix):
                try:
                    event = self._map_event(json.loads(line[len(vm_prefix):]))
                except json.JSONDecodeError:
                    self.console.append(line)
                    continue
                self._append_event(event)
                continue
            marker = line.find(prefix)
            if marker < 0:
                self.console.append(line)
                continue
            if marker:
                self.console.append(line[:marker])
            try:
                event = self._map_event(json.loads(line[marker + len(prefix):]))
            except json.JSONDecodeError:
                self.console.append(line)
                continue
            self._append_event(event)
            if event.get("paused") or event.get("event") in acknowledgements or event.get("event") in {"approval_required", "input_request", "session_end", "error"}:
                return event

    def command(self, command: str) -> dict:
        if self.process.poll() is not None:
            return {"event": "process_exit", "exit_code": self.process.returncode}
        if not re.match(r"^(?:step|over|out|continue|quit|break\s+\d+|clear\s+\d+|runto\s+\d+|(?:approve|deny)\s+\d+|input\s+(?:[0-9A-Fa-f]+|-)|set(?:local|upvalue)\s+\d+\s+lua\s+[0-9A-Fa-f]+)$", command):
            raise ValueError(f"unsupported debugger command: {command}")
        assert self.process.stdin is not None
        self.process.stdin.write(command + "\n")
        self.process.stdin.flush()
        acknowledgements = {"breakpoint_set"} if command.startswith("break ") else {"breakpoint_cleared"} if command.startswith("clear ") else set()
        return self.read_until_stop(acknowledgements)

    def trace_data(self) -> dict:
        return {
            "version": 1,
            "mode": "live",
            "guard": self.guard,
            "vm_trace": self.vm_trace,
            "target": str(self.inp),
            "lua": self.lua_executable,
            "max_events": self.max_events,
            "exit_code": self.process.poll(),
            "timed_out": False,
            "events": self.events,
            "console": self.console,
            "stderr": [],
            "malformed_events": [],
        }

    def close(self) -> None:
        try:
            if self.process.poll() is None:
                try:
                    if self.events and self.events[-1].get("event") in ("session_end","error"):
                        self.process.wait(timeout=2)
                    else:
                        self.command("quit")
                        self.process.wait(timeout=2)
                except (OSError, subprocess.TimeoutExpired):
                    self.process.terminate()
                    self.process.wait(timeout=2)
        finally:
            if self.process.stdin is not None:
                try:
                    self.process.stdin.close()
                except OSError:
                    if self.process.poll() is None:
                        raise
            if self.process.stdout is not None:
                self.process.stdout.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close()


class LiveDebugSession:
    """Thread-safe asynchronous facade used by the browser debug server."""

    def __init__(self, debugger: LiveDebugger):
        self.debugger = debugger
        self.lock = threading.Lock()
        self.current: dict | None = None
        self.last_pause: dict | None = None
        self.running = True
        self.error: str | None = None
        self.breakpoints: set[int] = set()
        self.worker = threading.Thread(target=self._wait, daemon=True)
        self.worker.start()

    def _wait(self, command: str | None = None) -> None:
        try:
            event = self.debugger.command(command) if command else self.debugger.read_until_stop()
            with self.lock:
                self.current = event
                if event.get("paused"):
                    self.last_pause = event
                self.running = False
        except Exception as exc:
            with self.lock:
                self.error = str(exc)
                self.running = False

    def _restart(self, breakpoints: list[int]) -> None:
        try:
            self.debugger.restart()
            event = self.debugger.read_until_stop()
            pause = event if event.get("paused") else None
            if pause:
                for line in breakpoints:
                    self.debugger.command(f"break {line}")
            with self.lock:
                self.current = event
                self.last_pause = pause
                self.running = False
        except Exception as exc:
            with self.lock:
                self.error = str(exc)
                self.running = False

    def command(self, command: str) -> None:
        with self.lock:
            if self.running:
                raise RuntimeError("target is already running")
            if command == "restart":
                self.running = True
                self.error = None
                breakpoints = sorted(self.breakpoints)
                self.worker = threading.Thread(target=self._restart, args=(breakpoints,), daemon=True)
                self.worker.start()
                return
            if self.debugger.process.poll() is not None:
                raise RuntimeError("target process has exited")
            match = re.match(r"^break\s+(\d+)$", command)
            if match:
                self.breakpoints.add(int(match.group(1)))
            match = re.match(r"^clear\s+(\d+)$", command)
            if match:
                self.breakpoints.discard(int(match.group(1)))
            self.running = True
            self.error = None
        self.worker = threading.Thread(target=self._wait, args=(command,), daemon=True)
        self.worker.start()

    def state(self) -> dict:
        with self.lock:
            trace = self.debugger.trace_data()
            return {
                "running": self.running,
                "current": self.current,
                "last_pause": self.last_pause,
                "error": self.error,
                "process_exit": self.debugger.process.poll(),
                "events": list(trace["events"]),
                "console": list(trace["console"]),
                "stderr": list(trace["stderr"]),
            }

    def close(self) -> None:
        self.debugger.close()


def make_debug_server(
    page: str,
    session: LiveDebugSession,
    host: str = "127.0.0.1",
    port: int = 8765,
) -> http.server.ThreadingHTTPServer:
    """Create the local HTTP bridge used by the live Debug tab."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def send_bytes(self, status: int, payload: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(payload)

        def send_json(self, status: int, value) -> None:
            self.send_bytes(status, json.dumps(value, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                self.send_bytes(200, page.encode("utf-8"), "text/html; charset=utf-8")
            elif self.path == "/api/state":
                self.send_json(200, session.state())
            else:
                self.send_json(404, {"error": "not found"})

        def do_POST(self):
            if self.path != "/api/command":
                self.send_json(404, {"error": "not found"})
                return
            try:
                length = min(int(self.headers.get("Content-Length", "0")), 4096)
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                command = body.get("command", "")
                if not isinstance(command, str):
                    raise ValueError("command must be a string")
                session.command(command)
                self.send_json(202, {"accepted": command})
            except (ValueError, RuntimeError, json.JSONDecodeError) as exc:
                self.send_json(409, {"error": str(exc)})

        def log_message(self, format, *args):
            return

    return http.server.ThreadingHTTPServer((host, port), Handler)


def serve_live_debugger(
    page: str,
    debugger: LiveDebugger,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
) -> dict:
    session = LiveDebugSession(debugger)
    server = make_debug_server(page, session, host, port)
    actual_host, actual_port = server.server_address[:2]
    display_host = "127.0.0.1" if actual_host in ("0.0.0.0", "::") else actual_host
    url = f"http://{display_host}:{actual_port}/"
    print(f"luaRE live debugger: {url}")
    print("Press Ctrl+C to stop the server and save the trace.")
    if open_browser:
        opener = threading.Timer(0.2, webbrowser.open, args=(url,))
        opener.daemon = True
        opener.start()
    try:
        server.serve_forever(poll_interval=0.1)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        session.close()
    return debugger.trace_data()


def run_cli_debugger(debugger: LiveDebugger) -> dict:
    """Run a small terminal frontend for the live debugger protocol."""
    event = debugger.read_until_stop()
    while True:
        kind = event.get("event", "event")
        location = f" line {event['line']}" if event.get("line") else ""
        anchor = f" @{event['sid']}" if event.get("sid") else ""
        function = f" in {event['function_name']}" if event.get("function_name") else ""
        print(f"[{kind}]{anchor}{location}{function}")
        if kind == "approval_required":
            print(f"  {event.get('capability', 'protected operation')}: {event.get('pseudo_source', event.get('callee', ''))}")
            print(f"  approve {event['request_id']}  or  deny {event['request_id']}")
        if kind in {"session_end", "error", "process_exit"}:
            if event.get("message"):
                print(event["message"], file=sys.stderr)
            break
        try:
            raw = input("(luaRE) ").strip()
        except EOFError:
            raw = "quit"
        aliases = {"s": "step", "n": "over", "o": "out", "c": "continue", "q": "quit"}
        command = aliases.get(raw, raw)
        if command == "locals":
            for item in event.get("locals", []):
                print(f"  {item['name']} = {item['value']}")
            continue
        if command in {"help", "?", ""}:
            print("s/step  n/over  o/out  c/continue  break N  clear N  approve N  deny N  locals  q/quit")
            continue
        try:
            event = debugger.command(command)
        except ValueError as exc:
            print(exc)
    return debugger.trace_data()


def analyze_file(
    inp: Path,
    out: Path | None,
    html_out: Path | None,
    trace_data: dict | None = None,
    project_data: dict | None = None,
):
    src = inp.read_text(encoding="utf-8")
    stmts = normalize_source(src)
    meta = annotate(stmts)
    rendered = render_lua(stmts)
    out = out or inp.with_name(inp.stem + ".flow.lua")
    out.write_text(rendered, encoding="utf-8")
    if html_out:
        html_out.write_text(render_html(stmts, meta, inp.name, trace_data, project_data=project_data, source_text=src), encoding="utf-8")
    return out, html_out


def main():
    p = argparse.ArgumentParser(description="Annotate Lua source with navigable flow/call anchors")
    p.add_argument("input", type=Path)
    p.add_argument("-o", "--output", type=Path)
    p.add_argument("--html", nargs="?", const=True, help="also generate interactive HTML viewer; optional path")
    p.add_argument("--trace", action="store_true", help="execute the input under Lua and record a runtime trace")
    p.add_argument("--debug-cli", action="store_true", help="pause and control the Lua target in an interactive terminal debugger")
    p.add_argument("--debug-web", "--gui", dest="debug_web", action="store_true", help="open the live browser debugger GUI")
    p.add_argument("--guard", action="store_true", help="suspend dangerous Lua operations until they are approved (live debugger only)")
    p.add_argument("--vm-trace", action="store_true", help="record opcode/register pseudo-source events from the bundled patched Lua VM")
    p.add_argument("--no-browser", action="store_true", help="serve --gui without opening the default browser")
    p.add_argument("--host", default="127.0.0.1", help="host used by --gui (default: 127.0.0.1)")
    p.add_argument("--port", type=int, default=8765, help="port used by --gui (default: 8765)")
    p.add_argument("--trace-out", type=Path, help="runtime trace JSON path (default: input.trace.json)")
    p.add_argument("--lua", default="lua", help="Lua interpreter used by dynamic analysis (default: lua)")
    p.add_argument("--trace-timeout", type=float, default=10.0, help="trace process timeout in seconds")
    p.add_argument("--max-events", type=int, default=20000, help="maximum runtime trace events")
    p.add_argument("--script-arg", action="append", default=[], help="argument passed to the traced Lua script; repeatable")
    p.add_argument("--project", nargs="?", const=True, help="create/update a .luare.json analysis project; optional path")
    args = p.parse_args()
    if args.guard and not (args.debug_web or args.debug_cli):
        p.error("--guard requires --gui or --debug-cli")
    if args.vm_trace and not (args.debug_web or args.debug_cli):
        p.error("--vm-trace requires --gui or --debug-cli")
    if args.vm_trace and args.lua == "lua":
        runtime_name = "lua.exe" if os.name == "nt" else "lua"
        bundled_runtime = Path(__file__).with_name("vendor") / "lua-5.3.6" / "src" / runtime_name
        if not bundled_runtime.exists():
            p.error(f"bundled patched Lua is not built: run the build command documented in README ({bundled_runtime})")
        args.lua = str(bundled_runtime.resolve())
    html_out = None
    if args.html:
        html_out = Path(args.html) if isinstance(args.html, str) else args.input.with_name(args.input.stem + ".flow.html")
    project_data = None
    project_path = None
    if args.project:
        project_path = Path(args.project) if isinstance(args.project, str) else args.input.with_name(args.input.stem + ".luare.json")
        existing_project = None
        if project_path.exists():
            try:
                existing_project = json.loads(project_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                p.error(f"invalid project JSON at {project_path}: {exc}")
        project_stmts = normalize_source(args.input.read_text(encoding="utf-8"))
        annotate(project_stmts)
        project_data = build_project(args.input, project_stmts, existing_project)
        project_path.write_text(json.dumps(project_data, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.debug_web:
        if args.trace or args.debug_cli:
            p.error("--debug-web cannot be combined with --trace or --debug-cli")
        print("warning: live debugging executes the target; use an OS/container sandbox for untrusted Lua", file=sys.stderr)
        source = args.input.read_text(encoding="utf-8")
        live_stmts = normalize_source(source)
        live_meta = annotate(live_stmts)
        output = args.output or args.input.with_name(args.input.stem + ".flow.lua")
        html_out = html_out or args.input.with_name(args.input.stem + ".flow.html")
        output.write_text(render_lua(live_stmts), encoding="utf-8")
        live_page = render_html(live_stmts, live_meta, args.input.name, live_debug=True, project_data=project_data, source_text=source)
        html_out.write_text(live_page, encoding="utf-8")
        try:
            with LiveDebugger(
                args.input,
                live_stmts,
                lua_executable=args.lua,
                max_events=args.max_events,
                script_args=args.script_arg,
                guard=args.guard,
                vm_trace=args.vm_trace,
            ) as debugger:
                trace_data = serve_live_debugger(live_page, debugger, args.host, args.port, not args.no_browser)
        except FileNotFoundError:
            p.error(f"Lua interpreter not found: {args.lua}")
        trace_out = args.trace_out or args.input.with_name(args.input.stem + ".trace.json")
        trace_out.write_text(json.dumps(trace_data, ensure_ascii=False, indent=2), encoding="utf-8")
        html_out.write_text(render_html(live_stmts, live_meta, args.input.name, trace_data, project_data=project_data, source_text=source), encoding="utf-8")
        print(output)
        print(html_out)
        print(trace_out)
        if project_path: print(project_path)
        return
    trace_data = None
    trace_out = None
    if args.trace and args.debug_cli:
        p.error("--trace and --debug-cli cannot be used together")
    if args.trace or args.debug_cli:
        print("warning: dynamic analysis executes the target; use an OS/container sandbox for untrusted Lua", file=sys.stderr)
        trace_stmts = normalize_source(args.input.read_text(encoding="utf-8"))
        annotate(trace_stmts)
        try:
            if args.debug_cli:
                with LiveDebugger(
                    args.input,
                    trace_stmts,
                    lua_executable=args.lua,
                    max_events=args.max_events,
                    script_args=args.script_arg,
                    guard=args.guard,
                    vm_trace=args.vm_trace,
                ) as debugger:
                    trace_data = run_cli_debugger(debugger)
            else:
                trace_data = collect_trace(
                    args.input,
                    trace_stmts,
                    lua_executable=args.lua,
                    timeout=args.trace_timeout,
                    max_events=args.max_events,
                    script_args=args.script_arg,
                )
        except FileNotFoundError:
            p.error(f"Lua interpreter not found: {args.lua}")
        trace_out = args.trace_out or args.input.with_name(args.input.stem + ".trace.json")
        trace_out.write_text(json.dumps(trace_data, ensure_ascii=False, indent=2), encoding="utf-8")
    out, hout = analyze_file(args.input, args.output, html_out, trace_data, project_data)
    print(out)
    if hout: print(hout)
    if trace_out: print(trace_out)
    if project_path: print(project_path)

if __name__ == "__main__":
    main()
