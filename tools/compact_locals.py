"""Prepare a separate Lua 5.3 diagnostic copy for oversized generated blocks.

Only handles straight-line local lifetimes. Reusing slots changes debug locals
and may change object lifetime. Never use this as an original execution oracle.
"""
import argparse
import heapq
from pathlib import Path

import tree_sitter as ts
import tree_sitter_lua


def walk(root):
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(reversed(node.named_children))


def _binding_list(declaration):
    node = next((n for n in declaration.named_children
                 if n.type == 'assignment_statement'), declaration)
    return next(n for n in node.named_children if n.type == 'variable_list')


def _scope_plan(block, prefix, starts, ends, names, count):
    """Insert lexical boundaries without replacing any original tokens.

    Each group starts before a declaration. Copy just the live bindings out
    and back in across the boundary. This leaf block cannot create closures
    or jump back into an earlier group (checked by _plan).
    """
    if count > 32:
        raise ValueError('too many live values to bridge')
    children = block.named_children
    cuts = []
    group_size = 0
    for i, start in enumerate(starts):
        if i and start == starts[i - 1]:
            group_size += 1
        else:
            if not cuts or group_size >= 80:
                cuts.append(start)
                group_size = 0
            group_size += 1
        if group_size > 96:
            raise ValueError('large indivisible declaration')
    slots = [prefix + str(i + 1).encode() for i in range(count)]
    def at(index, text):
        pos = children[index].start_byte
        return pos, pos, text

    edits = [at(cuts[0], b'local ' + b','.join(slots) + b'; do ')]
    j, active = 0, []
    for cut in cuts[1:]:
        active = [b for b in active if ends[b] >= cut]
        while j < len(starts) and starts[j] < cut:
            if ends[j] >= cut:
                active.append(j)
            j += 1
        live = [names[b] for b in active]
        if len(set(live)) != len(live):
            raise ValueError('ambiguous shadowing at scope boundary')
        if live:
            left = b','.join(slots[:len(live)])
            right = b','.join(live)
            edits.append(at(cut, b' ' + left + b'=' + right + b' end do local ' +
                            right + b'=' + left + b'; '))
        else:
            edits.append(at(cut, b' end do '))
    last = next(n for n in reversed(children) if n.type != 'comment')
    edits.append((last.end_byte, last.end_byte, b' end '))
    return edits, (len(starts), count)


def _plan(block, prefix, preserve=False):
    # Only top-level declarations in a leaf block. In particular do not
    # recycle captured locals, loop-carried values or a repeat-until guard.
    if block.parent and block.parent.type == 'repeat_statement':
        raise ValueError('repeat condition may still read block locals')
    bindings, uses, starts, ends, keywords = {}, [], [], [], []
    originals = []
    for i, statement in enumerate(block.named_children):
        declared = []
        if statement.type == 'variable_declaration':
            names = _binding_list(statement)
            if names.parent == statement:
                raise ValueError('expected initialized locals')
            declared = [n for n in names.named_children if n.type != 'comment']
            if not declared or any(n.type != 'identifier' or n.text == b'_ENV' for n in declared):
                raise ValueError('unsupported local binding')
            keywords.append(statement.children[0])
        lhs = {n.start_byte for n in declared}
        for node in walk(statement):
            if node.type in ('block', 'function_declaration', 'function_definition',
                             'goto_statement', 'label_statement', 'for_statement',
                             'repeat_statement', 'while_statement', 'attribute'):
                raise ValueError('unsupported nested scope or control flow')
            if node.type != 'identifier' or node.start_byte in lhs:
                continue
            parent = node.parent
            if ((parent.type == 'dot_index_expression' and parent.child_by_field_name('field') == node)
                    or (parent.type == 'method_index_expression' and parent.child_by_field_name('method') == node)
                    or (parent.type == 'field' and parent.child_by_field_name('name') == node
                        and parent.children[0].type != '[')):
                continue
            binding = bindings.get(node.text)
            if binding is not None:
                uses.append((node, binding))
                ends[binding] = i
        # All RHS expressions see the previous bindings, including local x=x.
        for node in declared:
            binding = len(starts)
            bindings[node.text] = binding
            originals.append(node.text)
            starts.append(i)
            ends.append(i)
            uses.append((node, binding))

    active, free, slots = [], [], []
    count = 0
    for start, end in zip(starts, ends):
        while active and active[0][0] < start:
            heapq.heappush(free, heapq.heappop(active)[1])
        if not free:
            count += 1
            heapq.heappush(free, count)
        slot = heapq.heappop(free)
        heapq.heappush(active, (end, slot))
        slots.append(prefix + str(slot).encode())
    if count >= 200:
        raise ValueError('too many simultaneous locals')
    if preserve:
        return _scope_plan(block, prefix, starts, ends, originals, count)
    edits = [(node.start_byte, node.end_byte, slots[b]) for node, b in uses]
    # Each rewritten assignment starts with an identifier. Whitespace keeps
    # adjacent tokens separate without adding empty statements after an
    # existing semicolon, which Luau rejects.
    intro = b'local ' + b','.join(dict.fromkeys(slots)) + b';'
    edits.extend((k.start_byte, k.end_byte, intro if i == 0 else b' ')
                 for i, k in enumerate(keywords))
    return edits, (len(starts), count)


def _comment_only_arms(node):
    # A trailing comment of an empty elseif/else arm can be a sibling
    # of that arm. Keep it with the preceding body until the next keyword.
    inside = comment = statement = False
    total = 0
    for child in node.children:
        if child.type in ('elseif_statement', 'else_statement', 'end'):
            total += int(comment and not statement)
            inside = comment = statement = False
        parts = child.children if child.type in ('elseif_statement', 'else_statement') else (child,)
        for part in parts:
            if part.type in ('then', 'else'):
                inside = True
            elif inside and part.type == 'comment':
                comment = True
            elif inside and part.is_named:
                statement = True
    return total


def _trailing_error_line(block):
    # Report the spelling in the input. A shadowed name or an unreachable
    # block is not proof of a runtime failure. Keep the literal private.
    last = next((n for n in reversed(block.named_children)
                 if n.type not in ('comment', 'empty_statement')), None)
    if last is None or last.type != 'function_call':
        return None
    name = last.child_by_field_name('name')
    args = last.child_by_field_name('arguments')
    if name is None or name.type != 'identifier' or name.text != b'error' or args is None:
        return None
    first = next((n for n in args.named_children if n.type != 'comment'), None)
    if first is not None and first.type == 'string':
        return last.start_point[0] + 1


def compact(data, *, diagnostics=None, preserve=False):
    if len(data) > 10 * 1024 * 1024:
        raise ValueError('source exceeds worker limit')
    parser = ts.Parser(ts.Language(tree_sitter_lua.language()))
    root = parser.parse(data).root_node
    if root.has_error:
        raise ValueError('invalid Lua syntax')
    prefix = b'__slot'
    while prefix in data:
        prefix += prefix
        if len(prefix) > 96:
            raise ValueError('cannot reserve a short slot prefix')
    edits, stats = [], []
    error_line = None
    for block in walk(root):
        if block.type not in ('chunk', 'block'):
            continue
        declarations = (n for n in block.named_children if n.type == 'variable_declaration')
        if sum(len(_binding_list(n).children_by_field_name('name')) for n in declarations) < 200:
            continue
        changes, counts = _plan(block, prefix, preserve)
        if diagnostics is not None and error_line is None:
            error_line = _trailing_error_line(block)
        edits.extend(changes)
        stats.append(counts)
        if preserve and diagnostics is not None:
            diagnostics["scopeGroups"] = diagnostics.get("scopeGroups", 0) + len(changes) - 1
    if not stats:
        raise ValueError('no block with at least 200 locals')
    result = bytearray()
    pos = 0
    for start, end, replacement in sorted(edits):
        result.extend(data[pos:start])
        result.extend(replacement)
        pos = end
    result.extend(data[pos:])
    if len(result) > 10 * 1024 * 1024 or parser.parse(bytes(result)).root_node.has_error:
        raise ValueError('invalid or oversized result')
    if diagnostics is not None:
        # Only count direct, comment-only arms. Ignore comments inside a
        # condition and do not infer which branch an earlier run selected.
        count = sum(_comment_only_arms(n) for n in walk(root) if n.type == 'if_statement')
        if count:
            diagnostics['commentOnlyBranches'] = count
        if error_line is not None:
            diagnostics['trailingErrorLine'] = error_line
    return bytes(result), stats


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('source', type=Path)
    cli.add_argument('output', type=Path)
    args = cli.parse_args()
    with args.source.open('rb') as f:
        copy, stats = compact(f.read(10 * 1024 * 1024 + 1))
    with args.output.open('xb') as f:
        f.write(copy)
    for before, after in stats:
        print(f'{before} locals -> {after} slots')
