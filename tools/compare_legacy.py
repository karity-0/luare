"""Compare two text scripts using the isolated Lua 5.3 legacy API subset.

Compare observed events, not source lines, bytecode or sampled branches.
The two workers share a random table seed for string-key iteration.
Use --table-seed to repeat a specific order. This does not sort tables.
With --recover, generate a candidate from the compiler plan and save it
only after a matching run. Reports contain no guest text.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import secrets
import subprocess

from logger import isolated


def _observe(source, table_seed):
    rc, data = isolated.capture(source, binary='logger53-linux', legacy53=True, table_seed=table_seed)
    rows = list(map(json.loads, data.splitlines()))
    if (len(rows) < 2 or rows[0].get('event') != 'start'
            or rows[0].get('isolation') != 'linux-seccomp-v1'
            or rows[0].get('legacy53') is not True):
        raise ValueError('Missing isolated Lua 5.3 legacy evidence')
    end = rows[-1]
    events, loads = [], []
    complete = rc == 0 and end['event'] == 'return'
    counts = Counter(r['event'] for r in rows)
    for row in rows[1:]:
        kind = row['event']
        if kind in ('condition', 'condition_limit'):
            continue
        code = row['code']
        if kind == 'source_load':
            digest = row.get('source_sha256', '')
            if not re.fullmatch('[0-9a-f]{64}', digest):
                raise ValueError('Missing nested source digest')
            loads.append((row['source_bytes'], digest, row['compiled']))
            code = loads[-1]
        elif kind in ('write', 'output', 'call', 'read', 'return'):
            # The standalone observer can render abbreviated values. Never
            # certify a match based on an omitted result or a clipped value.
            if ('--[[' in code or len(code.encode()) >= 4093
                    or (kind == 'return' and code.startswith('--') and code != '-- finished')):
                complete = False
        elif kind == 'blocked':
            complete = False
        events.append((kind, row.get('thread'), code))
    types = end.get('return_types', [])
    if (len(types) != end.get('return_count') or len(types) > 12
            or any(t not in ('integer', 'float', 'boolean', 'string', 'nil') for t in types)):
        complete = False
    summary = dict(status=end['event'], complete=complete, outputs=counts['output'],
                   writes=counts['write'], raised=counts['raised'], blocked=counts['blocked'],
                   source_bytes=[n for n, _, _ in loads], compiled=sum(c for _, _, c in loads))
    return summary, (events, types), loads, end.get('lua53_ir')


def _result(first, second):
    a, left, src, _ = first
    b, right, dst, _ = second
    return dict(match=a['complete'] and b['complete'] and left == right,
                events_equal=left == right, sources_equal=src == dst, original=a, candidate=b)


def compare(original, candidate, *, table_seed=None):
    isolated.verify('logger53-linux')
    if table_seed is None:
        table_seed = secrets.randbits(32)
    return dict(_result(_observe(original, table_seed), _observe(candidate, table_seed)),
                table_seed=table_seed)


def recover(original, output, *, table_seed=None):
    isolated.verify('logger53-linux')
    if table_seed is None:
        table_seed = secrets.randbits(32)
    first = _observe(original, table_seed)
    if not first[0]['complete'] or not first[3]:
        return dict(match=False, original=first[0], saved=False, table_seed=table_seed)
    try:
        generated = subprocess.run(['node', Path(__file__).with_name('recover_legacy.cjs')],
                                   input=json.dumps(first[3]).encode(), capture_output=True, timeout=30)
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        reason = 'Node.js unavailable' if isinstance(exc, FileNotFoundError) else 'recovery timeout'
        return dict(match=False, original=first[0], saved=False, reason=reason, table_seed=table_seed)
    if generated.returncode or not generated.stdout.strip():
        return dict(match=False, original=first[0], saved=False, reason='unsupported compiler plan',
                    table_seed=table_seed)
    result = _result(first, _observe(generated.stdout, table_seed))
    if result['match']:
        with output.open('xb') as f:
            f.write(generated.stdout)
    return dict(result, saved=result['match'], table_seed=table_seed)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('original', type=Path)
    parser.add_argument('candidate', type=Path)
    parser.add_argument('--recover', action='store_true', help='Create a new file at the candidate path')
    parser.add_argument('--table-seed', type=int, help='Lua 5.3 string-key iteration seed')
    args = parser.parse_args()
    if args.table_seed is not None and not 0 <= args.table_seed < 2**32:
        parser.error('Expected a 32-bit unsigned table seed')

    def read(path):
        with path.open('rb') as f:
            return f.read(isolated.MAX + 1)

    if args.recover:
        try:
            result = recover(read(args.original), args.candidate, table_seed=args.table_seed)
        except FileExistsError:
            parser.error('Candidate file already exists')
    else:
        result = compare(read(args.original), read(args.candidate), table_seed=args.table_seed)
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result['match'] else 1)
