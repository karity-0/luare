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

from workbench import asset, enhance_workspace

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
    page = (asset("flow.html").replace("@STYLE@", asset("palette.css") + asset("flow.css"))
            .replace("@SCRIPT@", asset("flow.js")))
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
