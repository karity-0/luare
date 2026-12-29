"""Read-only source and JSONL adapters. No runtime imports or process launch."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import uuid

MAX_BYTES = 16 * 1024 * 1024
MAX_ROWS = 20_000


def digest(data):
    return sha256(data).hexdigest()


def normalize(data):
    return data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")


def snapshot(data, statements=None, cfg=None, metadata=None, *, version=1):
    """Reuse the project graph and IDs when supplied. All offsets are half-open."""
    import lua_flow as flow
    from workbench import VERSION
    text = normalize(data)
    if statements is None:
        statements = flow.normalize_source(text)
    if metadata is None:
        metadata = flow.annotate(statements)
    if cfg is None:
        cfg = flow.build_cfg(statements)
    graph = flow.build_statement_cfg(statements)
    lines = text.split('\n')
    starts = [3 if data.startswith(b'\xef\xbb\xbf') else 0]
    starts.extend(m.end() for m in re.finditer(rb'\r\n?|\n',data))
    scopes, functions, items = [], [], []
    offset, previous = 0, None
    for i, st in enumerate(statements):
        while scopes and i > scopes[-1][0]:
            scopes.pop()
        if st.kind == 'comment':
            continue
        n = st.src_line
        if previous != n:
            offset, previous = 0, n
            byte = starts[n-1] if 1 <= n <= len(starts) else None
        line = lines[n-1] if 1 <= n <= len(lines) else ''
        at = line.find(st.text,offset) if offset >= 0 else -1
        span = None
        if at >= 0 and byte is not None:
            start = byte + len(line[offset:at].encode())
            byte = start + len(st.text.encode())
            span, offset = [start,byte], at+len(st.text)
        else:
            offset = -1
        item = dict(id=st.sid, line=n, kind=st.kind, text=st.text, bytes=span,
                    block=cfg['statement_to_block'].get(st.sid),
                    function=scopes[-1][1] if scopes else 'main')
        items.append(item)
        frame = metadata['blocks'].get(i)
        if frame and frame['kind'] == 'function':
            functions.append(dict(id=st.sid, parent=item['function'], line=n,
                                  name=flow.extract_function_name(st.text),end=statements[frame['end']].src_line))
            scopes.append((frame['end'],st.sid))
    from luau_syntax import attach_ranges
    attach_ranges(data, items)
    return dict(schema=1, engine=VERSION, session=uuid.uuid4().hex,
                source=dict(hash=digest(text.encode()),raw=digest(data),version=version,
                            lines=len(lines),bytes=len(data),normalization='UTF-8 no BOM, LF'),
                functions=functions,statements=items,edges=graph['edges'],
                blocks=[{k:b[k] for k in ('id','statements','line','end_line')} for b in cfg['nodes']],
                blockEdges=cfg['edges'])


def transformation(context, text, kind):
    """Only unique unchanged statements give textual candidates, never proven bindings."""
    from lua_flow import normalize_source
    original = [s['text'] for s in context['statements']]
    target = [s.text for s in normalize_source(text) if s.kind!='comment']
    before, after = Counter(original), Counter(target)
    stable = {s['text']:s['id'] for s in context['statements'] if before[s['text']]==1}
    return dict(kind=kind, hash=digest(text.encode()), parent=context['source']['hash'],
                evidence='INFERRED',locations=[stable.get(t) if after[t]==1 else None for t in target])


def read_stream(data, limit=MAX_BYTES):
    if len(data)>limit:
        raise ValueError("Trace exceeds byte limit.")
    lines = data.removeprefix(b'\xef\xbb\xbf').rstrip().split(b'\n')
    rows = []
    for i,line in enumerate(lines,1):
        if not line.strip():
            continue
        if len(rows)>=MAX_ROWS:
            raise ValueError("Too many trace events.")
        try:
            row = json.loads(line.decode('utf-8'))
        except (ValueError,RecursionError) as exc:
            if i == len(lines) and rows and line.lstrip().startswith(b'{'):
                rows.append(dict(event='limit',line=-1,code='-- truncated JSONL',
                                 reason='truncated or invalid final record',summary_partial=True))
                break
            raise ValueError(f"Invalid JSON at line {i}.") from exc
        if not isinstance(row,dict) or not isinstance(row.get('event'),str):
            raise ValueError(f"Invalid trace event at line {i}.")
        if not (i==len(lines) and row['event']=='limit' and not row.get('code')):
            if type(row.get('line')) is not int or not isinstance(row.get('code'),str):
                raise ValueError(f"Missing code or line in event {i}.")
        rows.append(row)
    if not rows:
        raise ValueError("Empty trace.")
    return rows


def bundle(source, paths):
    if not 1<=len(paths)<=8:
        raise ValueError('Select one to eight reports')
    context = snapshot(Path(source).read_bytes()) if source else None
    reports = []
    remaining = MAX_BYTES
    for path in paths:
        with Path(path).open('rb') as stream:
            buf = stream.read(remaining+1)
        reports.append(read_stream(buf,remaining))
        remaining -= len(buf)
    return dict(context=context,reports=reports)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',type=Path)
    parser.add_argument('reports',nargs='+',type=Path)
    options = parser.parse_args()
    print(json.dumps(bundle(options.source,options.reports),allow_nan=False))
