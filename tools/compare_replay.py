"""Compare two local Luau programs in fresh, isolated workers.

Run as python -m tools.compare_replay ORIGINAL CANDIDATE on Linux.
Repeat --signal for a sequence of up to four visible choices. Use
--inspect-next-menu to discover the next set of IDs at main return.
--input-after-ms samples the first menu at a scheduler boundary at or after
the specified virtual time. It does not keep an exited script alive.
--frame-hz selects the simulated client cadence (default 60). A matching
prefix or repeated error never passes. --allow-background accepts a matching
main return with one steadily repeating timer through the observation window.
--long-timers extends replay to 32768 virtual frames and 65536 background
resumes. CPU, memory, event and instruction limits remain in effect.
--long-compute gives each local replay up to 90 CPU seconds and 24 billion
instructions. Normal runs and loader checks keep their existing budgets.
--profile both runs both offline profiles and keeps their verdicts separate.
Only a match in both profiles gives an overall pass in that mode.
Use --tick-us 1000 to advance the guest clock by 1 ms per query when
comparing programs that record elapsed time.
--http-stubs supplies one shared local snapshot manifest to all workers.
--probe-loaders separately tests GET -> compile -> execution with inert
local responses. Its verdict does not certify the rest of the program.
--loader-only scores the observed prefix through the last executed probe.
It requires every observed GET response to compile and run in its own frame.
Check loader_match and each run's status for truncated or divergent tails.
frame_cycle identifies a local loop with no normal exit while calls return.
Exceptions or cancellation can still unwind the frame.
integer_writes compares successful integer buffer writes by ordinal,
separately from externally visible behavior. Its prefix is a lower bound.
"""
import argparse
import math
from collections import Counter
import json
import re
from pathlib import Path
import secrets
import time

from logger import isolated
from tools.replay_state import ReplayState


def spawn_characters(data, peers=None):
    """Explicit local scenario. Keep the setup on line one to preserve source lines."""
    if peers is not None and (type(peers) is not int or not 1 <= peers <= 11):
        raise ValueError('invalid peer count')
    expected = str((peers or 0)+1).encode()
    return (b'do local players=game:GetService("Players") local all=players:GetPlayers() '
            b'assert(#all==' + expected + b' and players.NumPlayers==#all) '
            b'for _,p in ipairs(all) do local c=Instance.new("Model") c.Name=p.Name '
            b'local root=Instance.new("Part",c) root.Name="HumanoidRootPart" '
            b'local head=Instance.new("Part",c) head.Name="Head" '
            b'Instance.new("Humanoid",c) c.Parent=workspace p.Character=c '
            b'assert(players:GetPlayerFromCharacter(c)==p) end end ' + data)


def replay_budget(long_compute, limit):
    if type(long_compute) is not bool:
        raise ValueError('Expected a boolean for long_compute')
    maximum = 24_000_000_000 if long_compute else 8_000_000_000
    if limit is None:
        limit = maximum if long_compute else 4_000_000_000
    if type(limit) is not int or not 1 <= limit <= maximum:
        raise ValueError(f'Replay instruction limit must be 1..{maximum}')
    return limit, 90 if long_compute else 20


def observe(data, *, seed, epoch_ms, tick_us=None, signal=None, limit=None, profile='plain',
            frame_hz=None, peers=None, spawned=False, inspect_next_menu=False, stubs=None,
            long_timers=False, input_after_ms=None, long_compute=False, strict_services=False):
    limit, cpu = replay_budget(long_compute, limit)
    isolated.verify('logger-linux')
    if spawned:
        data = spawn_characters(data, peers)
    rc, raw = isolated.capture(
        data, local_source=True, optimize=True, effects_only=True, compact=True,
        pooled_retry=True, deadline_cap=time.monotonic()+(115 if long_compute else 26),
        limit=limit, long_compute=long_compute,
        replay_events=True, replay_seed=seed, replay_epoch_ms=epoch_ms, long_timers=long_timers,
        strict_services=strict_services,
        replay_tick_us=tick_us, replay_frame_hz=frame_hz, replay_peers=peers, ui_choice=signal,
        inspect_next_menu=inspect_next_menu, input_after_ms=input_after_ms,
        profile={'executor': profile}, stubs=stubs)
    rows = [json.loads(line) for line in raw.splitlines()]
    if (len(rows) != 2 or rows[0].get('isolation') != 'linux-seccomp-v1'
            or rows[0].get('profile', {}).get('executor') != profile
            or rows[0].get('replay_seed') != seed
            or rows[0].get('replay_epoch_ms') != epoch_ms
            or rows[0].get('replay_tick_us') != tick_us
            or rows[0].get('input_after_ms') != input_after_ms
            or rows[0].get('long_timers', False) != long_timers
            or rows[0].get('strict_services', False) != strict_services
            or rows[0].get('replay_frame_hz') != frame_hz
            or rows[0].get('replay_cpu_seconds') != cpu
            or rows[0].get('step_limit') != limit
            or not rows[0].get('replay_summary') or 'replay_events' not in rows[1]
            or rows[1].get('replay_incomplete')):
        raise ValueError('Missing isolated replay evidence')
    return rc, rows[1]


def compare_loaders(original, candidate, *, seed, epoch_ms, profile='plain', tick_us=None,
                    limit=4000000000, peers=None, spawned=False, frame_hz=None):
    """Discover GETs on the original only. Never fetch URLs or report guest text."""
    isolated.verify('logger-linux')
    stubs = {}
    # A hard-coded chunk in the candidate must not pass for a fetched body.
    nonce = secrets.token_hex(8)
    methods = ('HttpGet', 'HttpGetAsync')

    def run(data):
        if spawned:
            data = spawn_characters(data, peers)
        rc, raw = isolated.capture(
            data, local_source=True, optimize=True, effects_only=True, compact=True,
            pooled_retry=True, deadline_cap=time.monotonic()+26, limit=limit,
            replay_seed=seed, replay_epoch_ms=epoch_ms, replay_tick_us=tick_us,
            replay_peers=peers, replay_frame_hz=frame_hz,
            profile={'executor': profile}, stubs=stubs or None)
        rows = list(map(json.loads, raw.splitlines()))
        start = rows[0]
        if (start.get('isolation') != 'linux-seccomp-v1' or start.get('replay_seed') != seed
                or start.get('replay_peers') != peers or start.get('replay_frame_hz') != frame_hz
                or start.get('replay_epoch_ms') != epoch_ms or start.get('replay_tick_us') != tick_us
                or start.get('profile', {}).get('executor') != profile):
            raise ValueError('Missing isolated loader evidence')
        return rc, rows

    # One blocked GET may prevent reaching the next. Bound discovery even
    # when the guest generates a fresh address on each retry.
    for attempt in range(9):
        left = run(original)
        missing = dict.fromkeys(r['http_url'] for r in left[1] if r['event'] == 'blocked'
                                and r.get('operation') in methods and r.get('http_url')
                                and r['http_url'] not in stubs)
        if not missing or attempt == 8 or len(stubs) + len(missing) > 32:
            break
        for url in missing:
            stubs[url] = f'print("loader_probe_{nonce}_{len(stubs)}")'.encode()
        isolated.stub_frame(stubs)

    bodies = {body.decode() for body in stubs.values()}

    def evidence(rc, rows):
        requests, compiled, executed = Counter(), Counter(), Counter()
        entries, events = {}, []
        blocked = boundary = 0
        for r in rows:
            kind = r['event']
            if kind in ('read', 'call', 'write', 'blocked', 'output', 'protected_error',
                        'source_load', 'return', 'error', 'task_wait', 'task_resume',
                        'task_error', 'callback_error', 'task_pending'):
                events.append((kind, r.get('code'), r.get('http_url'), r.get('preview'),
                               r.get('virtual_time'), r.get('due')))
            if kind == 'blocked':
                blocked += 1
            if r.get('stubbed') and r.get('operation') in methods:
                requests[stubs[r['http_url']].decode()] += 1
            if kind == 'source_load' and r.get('compiled') and r.get('preview') in bodies:
                body = r['preview']
                if r.get('source_bytes') == len(body) and compiled[body] < requests[body]:
                    entries[r['entry_proto']] = body
                compiled[body] += 1
            if kind == 'output' and r.get('frames'):
                # Printing the marker from the caller is not proof of execution.
                body = entries.pop(r['frames'][0].get('proto'), None)
                if body and body == r.get('code'):
                    executed[body] += 1
                    boundary = len(events)
        end = rows[-1]['event']
        loaded = bool(requests) and requests == compiled == executed and not blocked
        complete = loaded and (rc, end) in ((0, 'return'), (1, 'error'))
        after = dict(Counter(e[0] for e in events[boundary:])) if boundary else None
        return events, boundary if loaded else 0, dict(
            complete=complete, requests=sum(requests.values()), compiled=sum(compiled.values()),
            executed=sum(executed.values()), blocked=blocked, status=end,
            reason=rows[-1].get('reason'), after_last_load=after)

    a, i, x = evidence(*left)
    b, j, y = evidence(*run(candidate))
    return dict(loader_match=x['complete'] and x == y and a == b, original=x, candidate=y,
                observed_loads_equal=i == j and i > 0 and a[:i] == b[:j],
                peers=peers or 0, spawned=spawned, frame_hz=frame_hz or 60,
                events_equal=a == b, profile=profile, seed=seed, epoch_ms=epoch_ms, tick_us=tick_us)


def verified_prefix(a, b):
    """Lower bound on equal events, independent of whether either run finished."""
    def points(t):
        final = t['replay_events']
        return {**t.get('replay_checkpoints', {}), str(final['count']): final['sha256']}

    left, right = points(a), points(b)
    return max((int(n) for n in left.keys() & right.keys() if left[n] == right[n]), default=0)


def compare_integer_writes(a, b, *, long_compute=False):
    """Compare only like-sized runs of successful integer buffer stores.

    The VM can stop at different points. In particular, two unequal trailing
    block lengths do not establish a divergence. No buffer IDs are compared.
    """
    left, right = (t.get('integer_writes') for t in (a, b))
    if left is None and right is None:
        return None
    size = 16384
    empty = dict(block_size=size, blocks=[], count=0, clipped=False)
    left = empty if left is None else left
    right = empty if right is None else right
    for item in left, right:
        count = item.get('count')
        if (item.get('block_size') != size or type(count) is not int
                or not 0 <= count <= (2048 if long_compute else 512) * size
                or type(item.get('clipped')) is not bool or not isinstance(item.get('blocks'), list)
                or len(item['blocks']) != count // size or ('tail' in item) != bool(count % size)
                or any(not isinstance(x, str) or not re.fullmatch('[0-9a-f]{64}', x)
                       for x in item['blocks'] + ([item['tail']] if count % size else []))):
            raise ValueError('Incomplete integer write evidence')
    prefix = 0
    mismatch = None
    for x, y in zip(left['blocks'], right['blocks']):
        if x != y:
            mismatch = [prefix + 1, prefix + size]
            break
        prefix += size
    same_count = left['count'] == right['count']
    if mismatch is None and same_count and 'tail' in left:
        if left['tail'] == right['tail']:
            prefix = left['count']
        else:
            mismatch = [prefix + 1, left['count']]
    clipped = left['clipped'] or right['clipped']
    return dict(original=left['count'], candidate=right['count'], verified_prefix=prefix,
                first_different_range=mismatch, clipped=clipped,
                observed_equal=same_count and not clipped and mismatch is None)


def error_kind(t):
    """Describe the reported failure without disclosing guest strings or URLs."""
    if t['event'] != 'error':
        return None
    code = t.get('code', '')
    if (t.get('requested_urls') or t.get('urls_clipped')) and code == '-- error: "Network access is disabled"':
        return 'offline_request'
    for message, label in (('attempt to call a nil value', 'nil_call'),
                           ('attempt to call a table value', 'table_call'),
                           ('attempt to index nil', 'nil_index'),
                           ('not enough memory', 'memory')):
        if message in code:
            return label
    return 'other'


def matching_background(a, b):
    """Require the same live timer at a full scheduler observation boundary."""
    keys = ('timer_thread', 'timer_interval', 'timer_due', 'consecutive_waits',
            'virtual_time', 'background_resumes')
    if any(a.get(k) is None or a[k] != b.get(k) for k in keys):
        return False
    for t in (a, b):
        state = t.get('replay_state', {})
        if (t.get('event') != 'suspended' or t.get('main_returned') is not True
                or t.get('pending_jobs') != 1 or state.get('jobs') != 1
                or state.get('repeating_timers') != 1 or state.get('parked') != 0
                or state.get('timer_only_thread') != t['timer_thread']
                or state.get('timer_only_pairs', 0) < 17 or t['timer_interval'] <= 0
                or t['background_resumes'] not in (16384, 65536)
                or t['timer_due'] <= t['virtual_time']):
            return False
    return True


def compare(original, candidate, *, allow_background=False, state=None, **options):
    if options.get('profile') == 'both':
        profiles = {name: compare(original, candidate, allow_background=allow_background, state=state, **{**options, 'profile': name})
                    for name in ('plain', 'executor')}
        return dict(match=all(r['match'] for r in profiles.values()), profiles=profiles)
    runs = [observe(data, **options) if state is None else state.run(observe,side,data,options)
            for side,data in zip(('original','candidate'),(original,candidate))]
    a, b = [tail for _, tail in runs]
    events = a['replay_events'] == b['replay_events']
    signal = options.get('signal')
    inputs = len(signal) if isinstance(signal, (tuple, list)) else int(signal is not None)
    delivered = all(t['replay_events']['inputs'] == inputs for _, t in runs)
    main = (a.get('main_exit') == b.get('main_exit')
            and a.get('main_exit', {}).get('partial') is False)
    returned = all(rc == 0 and t['event'] == 'return' for rc, t in runs)
    completed = returned and delivered and events and main and a['code'] == b['code']
    writes = compare_integer_writes(a, b, long_compute=options.get('long_compute', False))
    background = (delivered and events and main and all(rc == 0 for rc, _ in runs)
                  and (writes is None or writes['observed_equal']) and matching_background(a, b))
    match = completed or (allow_background and background)

    error_equal = (delivered and events and a['event'] == b['event'] == 'error'
                   and bool(a.get('code')) and a['code'] == b.get('code'))

    def summary(t):
        # The same event count can cover very different amounts of work.
        # Expose only worker counters, never the bytes or guest object IDs.
        writes = {v['name']: {k: v[k] for k in ('compared_writes', 'changed_writes',
                                               'last_changed_write', 'distinct_offsets')}
                  for v in t.get('recent_builtins', ()) if v.get('compared_writes')}
        return dict(status=t['event'], reason=t.get('reason'), steps=t.get('observed_steps'),
                    failure_site=t.get('failure_site'),
                    recent_buffer_writes=writes,
                    error_kind=error_kind(t), http_observed=bool(t.get('requested_urls') or t.get('urls_clipped')),
                    main_returned='main_exit' in t, state=t.get('replay_state'),
                    timer_thread=t.get('timer_thread'), consecutive_waits=t.get('consecutive_waits'),
                    timer_interval=t.get('timer_interval'),
                    menus=t.get('replay_menus', []), thread=t.get('thread'),
                    frame_cycle=t.get('frame_cycle'),
                    **t['replay_events'])
    long_compute = options.get('long_compute', False)
    limit, cpu = replay_budget(long_compute, options.get('limit'))
    scenario = dict(profile=options.get('profile', 'plain'), seed=options['seed'],
                    cpu_seconds=cpu, instruction_limit=limit,
                    epoch_ms=options['epoch_ms'], tick_us=options.get('tick_us'),
                    http_snapshots=len(options.get('stubs') or {}),
                    long_timers=options.get('long_timers', False),
                    frame_hz=options.get('frame_hz') or 60, peers=options.get('peers') or 0,
                    spawned=options.get('spawned', False), signals=signal)
    if options.get('input_after_ms') is not None:
        scenario['input_after_ms'] = options['input_after_ms']
    if options.get('strict_services'):
        scenario['strict_services'] = True
    return dict(match=match, scenario=scenario, error_equal=error_equal,
                completed_match=completed, background_match=background, integer_writes=writes,
                events_equal=events, input_delivered=delivered,
                main_exit_equal=main, verified_prefix=verified_prefix(a, b),
                original=summary(a), candidate=summary(b))


def _arguments(args):
    """Encode data as literal Luau arguments. Never accept an expression."""
    if type(args) is not list or len(args)>16:
        raise ValueError('Expected up to 16 arguments')
    def literal(v):
        if v is None:return 'nil'
        if type(v) is bool:return 'true' if v else 'false'
        if type(v) in (float,int) and abs(v)<2**53 and math.isfinite(v):return repr(v)
        if type(v) is str and len(v.encode())<=1024:
            return '"'+''.join('\\%03d'%b for b in v.encode())+'"'
        raise ValueError('Expected a bounded string, number, boolean or null')
    return ','.join(map(literal,args)).encode()


def _case_source(data,args,call):
    if args is None and call is None:return data
    invocation=b'(function(...) '+data.removeprefix(b'\xef\xbb\xbf')+b'\nend)('+(args or b'')+b')'
    if call is not None:invocation=b'('+invocation+b')('+call+b')'
    return b'return '+invocation


def compare_cases(original,candidate,cases,*,state=None,**defaults):
    """Keep independent terminal verdicts. Stop neither at the first match nor at a shared error."""
    if not isinstance(cases,list) or not 1<=len(cases)<=64:
        raise ValueError('Expected 1..64 replay cases')
    if state is None:state=ReplayState()
    start_hits,start_runs=state.hits,state.executions
    allowed={'name','args','call','profile','seed','tick_us','frame_hz','peers',
             'spawned','signal','input_after_ms','strict_services'}
    results={}
    for i,case in enumerate(cases,1):
        if type(case) is not dict or case.keys()-allowed:raise ValueError('Unknown replay case option')
        opts=case.copy()
        name=opts.pop('name',str(i))
        if type(name) is not str or not re.fullmatch(r'[\w .-]{1,80}',name) or name in results:
            raise ValueError('Expected unique case names')
        args=_arguments(opts.pop('args')) if 'args' in opts else None
        call=_arguments(opts.pop('call')) if 'call' in opts else None
        if opts.get('profile','plain') not in ('plain','executor','both'):
            raise ValueError('Invalid replay case profile')
        if any(type(opts.get(key,False)) is not bool for key in ('strict_services','spawned')):
            raise ValueError('Invalid replay case switch')
        options={**defaults,**opts}
        try:
            r=compare(_case_source(original,args,call),_case_source(candidate,args,call),state=state,**options)
        except TimeoutError:
            r={'match':False,'interrupted':True}
        r['entry_arguments']=None if args is None else len(case['args'])
        r['returned_function_arguments']=None if call is None else len(case['call'])
        results[name]=r
    failed=[name for name,r in results.items() if not r['match']]
    return dict(match=not failed,passed=len(results)-len(failed),total=len(results),failed=failed,cases=results,
                reused=state.hits-start_hits,executed=state.executions-start_runs)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('original', type=Path)
    parser.add_argument('candidate', type=Path)
    parser.add_argument('--seed', type=int, required=True)
    parser.add_argument('--epoch-ms', type=int, required=True)
    parser.add_argument('--tick-us', type=int, help='Virtual microseconds per guest clock read')
    parser.add_argument('--profile', choices=('plain', 'executor', 'both'), default='plain')
    parser.add_argument('--cases',type=Path,help='JSON array of independent inputs and replay settings')
    parser.add_argument('--state-dir',type=Path,help='Resume completed runs from a trusted local directory')
    parser.add_argument('--http-stubs', type=Path, help='Local HTTP snapshot manifest for both inputs')
    loaders = parser.add_mutually_exclusive_group()
    loaders.add_argument('--probe-loaders', dest='loader_check', action='store_const', const='loader_match',
                         help='Require matching offline loads and identical terminal traces')
    loaders.add_argument('--loader-only', dest='loader_check', action='store_const', const='observed_loads_equal',
                         help='Verify offline GET through execution, reporting the continuation separately')
    parser.add_argument('--long-compute', action='store_true',
                        help='Allow 90 CPU seconds and up to 24 billion instructions per local input')
    parser.add_argument('--instruction-limit', type=int,
                        help='Instructions per paired replay (normally 4 billion, maximum 8 billion without --long-compute)')
    parser.add_argument('--frame-hz', type=int, choices=(30, 60))
    parser.add_argument('--long-timers', action='store_true')
    parser.add_argument('--strict-services', action='store_true',
                        help='Reject undeclared service fields after resolving known children')
    parser.add_argument('--allow-background', action='store_true',
                        help='Accept matching main returns with one recurring background timer')
    parser.add_argument('--peers', type=int, choices=range(1, 12),
                        help='Add service-owned, unspawned players to the offline client')
    parser.add_argument('--spawn-characters', action='store_true',
                        help='Prepend a minimal offline character setup for every player')
    parser.add_argument('--signal', type=int, action='append')
    parser.add_argument('--input-after-ms', type=int, help='Earliest virtual time for the first menu')
    parser.add_argument('--inspect-next-menu', action='store_true')
    args = parser.parse_args()
    if (args.cases or args.state_dir) and args.loader_check:
        parser.error('Input cases and checkpoints require paired program replay')
    if args.loader_check and (args.long_compute or args.instruction_limit is not None):
        parser.error('Compute settings require a non-loader replay')
    try:
        limit, _ = replay_budget(args.long_compute, args.instruction_limit)
    except ValueError as exc:
        parser.error(str(exc))
    if args.input_after_ms is not None and (args.loader_check or not 1 <= args.input_after_ms <= 3600000):
        parser.error('Delayed input requires a non-loader replay and 1..3600000 ms')

    def read(path):
        with path.open('rb') as f:
            return f.read(isolated.MAX+1)

    if args.loader_check:
        if args.strict_services:
            parser.error('Strict service lookup requires a non-loader replay')
        if args.http_stubs or args.profile == 'both' or args.signal or args.inspect_next_menu or args.long_timers or args.allow_background:
            parser.error('Loader probes require one profile and no snapshots, UI inputs or long timers')
        result = compare_loaders(read(args.original), read(args.candidate), seed=args.seed,
                                 peers=args.peers, spawned=args.spawn_characters, frame_hz=args.frame_hz,
                                 epoch_ms=args.epoch_ms, profile=args.profile, tick_us=args.tick_us)
        if args.loader_check == 'observed_loads_equal':
            result['loader_recovery_percent'] = 100 if result['observed_loads_equal'] else None
        print(json.dumps(result, indent=2))
        raise SystemExit(0 if result[args.loader_check] else 1)

    try:
        stubs = isolated.read_stubs(args.http_stubs) if args.http_stubs else None
    except (OSError, ValueError, RecursionError):
        parser.error('Invalid HTTP snapshot manifest or response file')
    options = dict(seed=args.seed, stubs=stubs,
                     epoch_ms=args.epoch_ms, tick_us=args.tick_us, signal=args.signal,
                     frame_hz=args.frame_hz, peers=args.peers, spawned=args.spawn_characters,
                     long_timers=args.long_timers, allow_background=args.allow_background,
                     limit=limit, long_compute=args.long_compute, strict_services=args.strict_services,
                     inspect_next_menu=args.inspect_next_menu, input_after_ms=args.input_after_ms,
                     profile=args.profile)
    original,candidate=read(args.original),read(args.candidate)
    state=ReplayState(args.state_dir) if args.state_dir else None
    if args.cases:
        try:
            with args.cases.open('rb') as stream:manifest=stream.read(262145)
            if len(manifest)>262144:raise ValueError('Case manifest exceeds 256 KiB')
            result=compare_cases(original,candidate,json.loads(manifest),state=state,**options)
        except (OSError,ValueError,RecursionError) as exc:
            parser.error(str(exc))
    else:
        result=compare(original,candidate,state=state,**options)
        if state:result.update(reused=state.hits,executed=state.executions)
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result['match'] else 1)
