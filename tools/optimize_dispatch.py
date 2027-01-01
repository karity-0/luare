"""Promote frequent cases in numeric Luau decision trees on a separate copy.

Profiles only affect layout. A shortcut needs a complete proof of every
comparison it elides. The unchanged tree handles every other input.
"""
import argparse
from collections import Counter
import json
import operator
from pathlib import Path
import re

from luau_syntax import parse_luau


OPS = {b'<': operator.lt, b'<=': operator.le, b'>': operator.gt,
       b'>=': operator.ge, b'==': operator.eq, b'~=': operator.ne}


def _walk(root):
    todo = [root]
    while todo:
        node = todo.pop()
        yield node
        if node.type != 'comment':
            todo.extend(reversed(node.named_children))


def _parse(data):
    root = parse_luau(data, timeout=4)
    if root is None or root.has_error or root.descendant_count > 650000:
        raise ValueError('Expected a complete Luau syntax tree')
    return root


def _integer(node, depth=0):
    # At this depth even the sum of all leaves stays exact in binary64.
    if depth > 4:
        return None
    if node.type == 'parenthesized_expression' and len(node.children) == 3:
        return _integer(node.children[1], depth + 1)
    if node.type == 'binary_expression' and len(node.children) == 3:
        lhs, op, rhs = node.children
        if op.text in (b'+', b'-'):
            a, b = _integer(lhs, depth + 1), _integer(rhs, depth + 1)
            if a is not None and b is not None:
                return a + b if op.text == b'+' else a - b
    if node.type == 'number' and re.fullmatch(rb'(?:0[xX][a-fA-F0-9]{1,8}|[0-9]{1,9})', node.text):
        return int(node.text, 16 if node.text.lower().startswith(b'0x') else 10)
    return None


def _test(statement, name):
    cond = statement.child_by_field_name('condition')
    if not cond or cond.type != 'binary_expression' or len(cond.children) != 3:
        return None
    lhs, op, rhs = cond.children
    if lhs.type != 'identifier' or lhs.text != name or op.text not in OPS:
        return None
    number = _integer(rhs)
    if number is None:
        return None
    return OPS[op.text], number, 1 if op.text in (b'==', b'~=') else 2


def _local(node, name):
    # Duplicating a global lookup could invoke __index a second time.
    for prev in node.parent.named_children:
        if prev.start_byte >= node.start_byte:
            break
        if prev.type != 'variable_declaration':
            continue
        for assignment in prev.named_children:
            if assignment.type == 'assignment_statement':
                lhs = assignment.named_children[0]
                if any(x.type == 'identifier' and x.text == name for x in lhs.named_children):
                    return True
    return False


def _case(statement, name, value, *, path=False):
    cost = 0
    for _ in range(32):
        block = None
        for branch in [statement, *statement.children_by_field_name('alternative')]:
            if branch.type == 'else_statement':
                block = next((x for x in branch.named_children if x.type == 'block'), None)
                break
            if branch.type == 'elseif_statement' and not path:
                return None
            test = _test(branch, name)
            if not test:
                return None
            op, literal, weight = test
            cost += weight
            if op(value, literal):
                block = branch.child_by_field_name('consequence')
                break
        if not block and path:
            return cost, b''
        if not block or block.type != 'block':
            return None
        body = [x for x in block.named_children if x.type not in ('empty_statement', 'comment')]
        if (len(body) == 1 and body[0].type == 'if_statement'
                and _test(body[0], name)):
            statement = body[0]
            continue
        if not body or block.end_byte - block.start_byte > 1024:
            return None
        if any(x.type in ('function_definition', 'function_declaration', 'comment')
               for x in _walk(block)):
            return None
        return cost, block.text
    return None


def _trace(node, sequence):
    """Peel a predicted path. The original if consumes the first miss exactly once."""
    if (not isinstance(sequence, list) or not 3 <= len(sequence) <= 128
            or any(type(v) is not int or not 0 <= v < 256 for v in sequence)):
        raise ValueError('Expected a period of 3 to 128 byte selectors')
    loop = node.parent.parent
    if not loop or loop.type != 'while_statement' or loop.child_by_field_name('condition').text != b'true':
        return None
    parts = [x for x in node.parent.named_children if x.type != 'empty_statement']
    if len(parts) != 3 or parts[1] != node:
        return None
    decl, _, step = parts
    match = re.fullmatch(rb'local\s+([A-Za-z_]\w*)\s*=\s*([A-Za-z_]\w*)\[([A-Za-z_]\w*)\]', decl.text)
    if not match or len(set(match.groups())) != 3:
        return None
    name, array, index = match.groups()
    if re.sub(rb'\s+', b'', step.text) != index + b'=' + index + b'+1':
        return None
    # Each success executes both the body and its original increment. Keep
    # the next lookup in a local, even when __index returns an unexpected key.
    # The last selector in the period always goes through the original tree.
    chunks = [b'repeat ']
    for value in sequence[:-1]:
        case = _case(node, name, value, path=True)
        if not case or re.search(rb'\b(?:break|continue)\b', case[1]):
            return None
        chunks.extend((b'if ', name, b'~=', str(value).encode(), b' then break end do ',
                       case[1], b' end ', step.text, b';', name, b'=', array, b'[', index, b'];'))
    chunks.append(b'until true; ')
    result = b''.join(chunks)
    return result if len(result) <= 32768 else None


def _constant_loop(root, loop, values):
    """Version a loop only for immutable lexical bindings, with a cold fallback."""
    if not isinstance(values, dict) or not 1 <= len(values) <= 12:
        raise ValueError('Expected 1 to 12 constants')
    names = []
    numbers = []
    for key, value in values.items():
        # Zero cannot distinguish +0 from -0 via an equality guard.
        if (not isinstance(key, str) or not re.fullmatch(r'[a-zA-Z_]\w{0,63}', key, re.ASCII)
                or type(value) is not int or not 1 <= value <= 2**31):
            raise ValueError('Invalid constant')
        names.append(key.encode())
        numbers.append(str(value).encode())
    if loop.end_byte - loop.start_byte > 32768:
        return None
    if any(x.type in ('function_definition', 'function_declaration') for x in _walk(loop)):
        return None
    # Require a single initializing declaration across the entire file.
    # Reject even shadowed writes, parameters and numeric/generic for bindings.
    bindings = Counter()
    for x in _walk(root):
        if x.type == 'identifier' and x.parent.type in (
                'variable_list', 'parameters', 'for_numeric_clause',
                'function_declaration', 'variable_declaration'):
            bindings[x.text] += 1
    for name in names:
        if bindings[name] != 1:
            return None
        scope = loop
        while scope.parent and not _local(scope, name):
            scope = scope.parent
        if not scope.parent:
            return None
    test = b' and '.join(k + b'==' + n for k, n in zip(names, numbers))
    return b'if ' + test + b' then local ' + b','.join(names) + b'=' + b','.join(numbers) + b' '


def optimize(data, profiles):
    """Map byte offsets to branch counts, a selector period, or loop invariants."""
    if not isinstance(profiles, dict):
        raise ValueError('Expected a profile object')
    root = _parse(data)
    edits = []
    loops = []
    traces = []
    end = 0
    attempts = 0
    for node in _walk(root):
        if node.start_byte < end or node.type not in ('if_statement', 'while_statement', 'repeat_statement'):
            continue
        freq = profiles.get(str(node.start_byte))
        if freq is None:
            continue
        attempts += 1
        if attempts > 64:
            raise ValueError('Too many profile sites')
        if node.type in ('while_statement', 'repeat_statement'):
            if not loops or node.start_byte >= loops[-1][1]:
                if len(loops) >= 4:
                    raise ValueError('Too many loop versions')
                guard = _constant_loop(root, node, freq)
                if guard:
                    loops.append((node.start_byte, node.end_byte, guard, len(freq)))
            continue
        if isinstance(freq, dict) and set(freq) == {'period'}:
            if len(traces) >= 4:
                raise ValueError('Too many traces')
            trace = _trace(node, freq['period'])
            if trace:
                traces.append((node.start_byte, trace, len(freq['period'])))
                end = node.end_byte
            continue
        if (not isinstance(freq, list) or len(freq) != 256
                or any(type(x) is not int or not 0 <= x <= 2**31 for x in freq)):
            raise ValueError('Invalid branch frequencies')
        cond = node.child_by_field_name('condition')
        if cond.type != 'binary_expression':
            continue
        name = cond.children[0].text
        if not _test(node, name) or not _local(node, name):
            continue
        total = sum(freq)
        if total < 32:
            continue
        # A numeric equality compiles to one conditional jump. Charge that
        # jump even to misses, including every unclassified observation.
        candidates = []
        for value, count in enumerate(freq):
            if count:
                case = _case(node, name, value)
                if case:
                    candidates.append((count, value, *case))
        prefix = []
        best = gain = covered = 0
        length = 0
        for count, value, cost, body in sorted(candidates, reverse=True)[:8]:
            gain += count * cost - (total - covered)
            covered += count
            prefix.append(name + b'==' + str(value).encode() + b' then ' + body)
            if gain > best:
                length, best = len(prefix), gain
        if length:
            start, end = node.start_byte, node.end_byte
            fast = b'if ' + b' elseif '.join(prefix[:length]) + b' else '
            edits.append((start, end, fast, length, best / total))
    patches = [(start, trace) for start, trace, _ in traces]
    for start, end, fast, _, _ in edits:
        patches.extend(((start, fast), (end, b' end ')))
    for start, end, guard, _ in loops:
        patches.extend(((start, guard), (end, b' else ' + data[start:end] + b' end ')))
    chunks = []
    pos = 0
    for at, patch in sorted(patches):
        chunks.extend((data[pos:at], patch))
        pos = at
    chunks.append(data[pos:])
    out = b''.join(chunks)
    if patches:
        _parse(out)
    report = [dict(offset=a, cases=n, estimated_steps_saved_per_visit=round(g, 3))
              for a, _, _, n, g in edits]
    report.extend(dict(offset=a, guarded_constants=n) for a, _, _, n in loops)
    report.extend(dict(offset=a, period=n) for a, _, n in traces)
    return out, report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('profile', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    with args.source.open('rb') as f:
        source = f.read(6 * 1024 * 1024 + 1)
    with args.profile.open('rb') as f:
        raw = f.read(1024 * 1024 + 1)
    if len(source) > 6 * 1024 * 1024:
        parser.error('Source too large')
    if len(raw) > 1024 * 1024:
        parser.error('Profile too large')
    result, edits = optimize(source, json.loads(raw))
    if not edits:
        parser.error('No eligible hot branches')
    with args.output.open('xb') as f:
        f.write(result)
    print(json.dumps(edits))
