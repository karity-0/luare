"""Optional Luau syntax ranges. The desktop also opens incomplete Lua files."""
from bisect import bisect_right
import re
import threading
import time


_recent = threading.local()
_MAX_SOURCE = 6 * 1024 * 1024


def parse_luau(data, *, timeout=1.25):
    if len(data) > _MAX_SOURCE:
        return None
    try:
        from tree_sitter import Language, Parser
        import tree_sitter_luau
        parser = Parser(Language(tree_sitter_luau.language()))
        deadline = time.monotonic() + timeout
        # The progress callback is only honored with the callable input API.
        return parser.parse(lambda pos, _: data[pos:pos+16384],
                            progress_callback=lambda *_: time.monotonic() >= deadline).root_node
    except (ImportError, TypeError, ValueError):
        return None


def compact_source(text):
    """Cut at syntax boundaries even inside a parenthesized function or a table.

    Byte offsets are from the normalized input. snapshot() maps them back to
    the original file. Invalid or oversized input uses the line scanner.
    """
    if len(text) < 4096 or len(text) > _MAX_SOURCE or 'function' not in text:
        return None
    if not re.search(r'^[^\n]{4096}', text, re.MULTILINE):
        return None
    data = text.encode()
    if len(data) > _MAX_SOURCE:
        return None
    root = parse_luau(data)
    _recent.value = (data, root)
    if not root or root.has_error or root.descendant_count > 650000:
        return None
    cuts = {0, len(data)}
    pending = [root]
    while pending:
        node = pending.pop()
        kind = node.type
        if kind in ('string', 'comment'):
            continue
        if kind in ('chunk', 'block'):
            for child in node.named_children:
                cuts.update((child.start_byte, child.end_byte))
        if kind in ('function_declaration','function_definition','if_statement','elseif_statement',
                    'else_statement','while_statement','for_statement','repeat_statement','do_statement'):
            for child in node.children:
                if child.type in ('end','else','elseif','until','else_statement','elseif_statement'):
                    cuts.add(child.start_byte)
                if child.type in ('end','else','then','repeat','do'):
                    cuts.add(child.end_byte)
                if child.type == 'parameters':
                    cuts.add(child.end_byte)
            if kind == 'function_definition':
                cuts.add(node.start_byte)
        if len(cuts) > 120000:
            return None
        pending.extend(reversed(node.named_children))
    result = []
    start = 0
    line = 1
    for stop in sorted(cuts):
        chunk = data[start:stop]
        trimmed = chunk.strip()
        if (len(trimmed) <= 256 and data.startswith(b'function', stop) and
                re.fullmatch(rb'(?:local\s+)?[A-Za-z_]\w*(?:[.:]\w+)*\s*=', trimmed)):
            # Keep local f = function(...) on one declaration anchor.
            continue
        if trimmed and trimmed != b';':
            first = len(chunk) - len(chunk.lstrip())
            result.append((trimmed.decode(), line + chunk.count(b'\n', 0, first)))
        line += chunk.count(b'\n')
        start = stop
    return result


def choice_parts(text):
    """Split a whole RHS if-expression without inventing an 'end' token."""
    if len(text) > 16384:
        return None
    data = text.encode()
    root = parse_luau(data)
    if not root or root.has_error or root.named_child_count != 1:
        return None
    stmt = root.named_child(0)
    if stmt.type == 'variable_declaration':
        stmt = stmt.named_children[-1]
    if stmt.type not in ('assignment_statement', 'return_statement'):
        return None
    values = stmt.named_children[-1]
    if values.type != 'expression_list' or values.named_child_count != 1:
        return None
    choice = values.named_child(0)
    if choice.type != 'if_expression':
        return None
    body = choice.child_by_field_name('consequence')
    tail = choice.named_children[-1]
    if not body or tail.type != 'else_clause' or choice.named_child_count != 3:
        return None
    return [data[:body.start_byte].decode().strip(), data[body.start_byte:tail.start_byte].decode().strip(),
            data[tail.start_byte:].decode().strip()]


def attach_ranges(data, items):
    """Attach exact byte offsets, including a possible BOM and CRLF."""
    bom = 3 if data.startswith(b'\xef\xbb\xbf') else 0
    raw = data[bom:]
    cached = getattr(_recent, 'value', None)
    _recent.value = None
    if cached and cached[1] is None and cached[0] == raw.replace(b'\r\n', b'\n').replace(b'\r', b'\n'):
        return
    root = cached[1] if cached and cached[0] == raw else parse_luau(raw)
    if not root:
        return
    indexed = [s for s in items if s['bytes']]
    starts = [s['bytes'][0] for s in indexed]
    if not starts or starts != sorted(starts):
        return
    pending = [(root, None)]
    budget = 420000
    while pending and budget:
        node, owner = pending.pop()
        budget -= 1
        start, end = bom + node.start_byte, bom + node.end_byte
        at = bisect_right(starts, start) - 1
        if at >= 0 and start < indexed[at]['bytes'][1] and not node.is_error:
            item = indexed[at]
            if start == starts[at] and node.type not in ('chunk', 'block') and 'syntax' not in item:
                item.update(syntax=node.type, column=node.start_point.column, owner=owner)
            # Compact functions can share a line (even a display row) with
            # their caller. Keep the enclosing function on each inner node.
            if (node.type in ('return_statement', 'function_call', 'update_statement',
                              'assignment_statement', 'break_statement')
                    and end <= item['bytes'][1] and len(item.setdefault('members', [])) < 48):
                item['members'].append(dict(kind=node.type, owner=owner, bytes=[start, end],
                                            column=node.start_point.column))
            condition = node.child_by_field_name('condition')
            family = 'condition'
            if node.type == 'for_statement':
                condition = node.child_by_field_name('clause')
                family = 'for'
            if node.type == 'binary_expression':
                token = node.child(1)
                if token and token.type in ('and', 'or'):
                    condition = node.child_by_field_name('left')
                elif token and token.type in ('<', '>', '<=', '>=', '==', '~='):
                    condition = node
            if condition:
                span = [condition.start_byte + bom, condition.end_byte + bom]
                pos = bisect_right(starts, span[0]) - 1
                if pos >= 0 and span[1] <= indexed[pos]['bytes'][1]:
                    ranges = indexed[pos].setdefault('conditions', [])
                    entry = dict(bytes=span, family=family)
                    if entry not in ranges and len(ranges) < 32:
                        ranges.append(entry)
            if node.type in ('function_declaration', 'function_definition'):
                owner = item['id']
                item['functionBytes'] = [start, end]
        if node.type not in ('string','comment') and node.named_child_count <= budget:
            pending.extend((child, owner) for child in reversed(node.named_children))
