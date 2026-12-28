"""Batch check of the bundled static plugin. Does not load targets into a VM."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from time import monotonic

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))


def graph_stats(source, result):
    from lua_flow import normalize_source, annotate, build_cfg
    from lua_outline import outline
    def stats(text, original=False):
        rows=None if original else outline(text)
        rows=rows or normalize_source(text)
        if len(rows)>24000:
            raise ValueError("static graph exceeds preview size")
        annotate(rows)
        cfg=build_cfg(rows)
        return len(rows),len(cfg["nodes"]),len(cfg["edges"])
    details=result["details"]
    group=next((k for k in ("methods","fragments") if details.get(k)),None)
    inputs=details[group].values() if group else [result["result"]]
    before=stats(source,True)
    after=[sum(group) for group in zip(*(stats(text) for text in inputs))]
    return {"original":before,"preview":after,"group":group or "result"}


def inspect(path: Path, graphs=False):
    started_at=monotonic()
    row={"file":path.name}
    try:
        data=path.read_bytes()
        row["sha256"]=hashlib.sha256(data).hexdigest()
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            target=root/"input.lua"
            target.write_bytes(data)
            request=root/"request.json"
            output=root/"result.json"
            request.write_text(json.dumps({"source_path":str(target),"options":{"decompile":False}}))
            entry=ROOT/"plugins"/"lua-deobfuscator"/"plugin.py"
            proc=subprocess.run([sys.executable,str(entry),str(request),str(output)],cwd=entry.parent,
                                capture_output=True,stdin=subprocess.DEVNULL,timeout=25)
            if proc.returncode:
                raise ValueError("plugin exit "+str(proc.returncode))
            result=json.loads(output.read_text(encoding="utf-8"))
            if result.get("error"):
                raise ValueError(result["error"])
            d=result["details"]
            row.update(kind=d["kind"], passes=d["passes"], methods=len(d.get("methods",{})),
                       bindings=d.get("aliases",0), calls=d.get("calls",0), blocks=len(d.get("blocks",{})),
                       unknown=d.get("unresolved",0), constants=d.get("pool",{}).get("entries",0),
                       lookups=d.get("pool",{}).get("lookups",0), decompiled=d["decompiled"],
                       changed=result["result"]!=data.decode("utf-8-sig"))
            row["input_blocks"]=[site["key"] for site in d.get("inputs",[])]
            row["entry_reached"]=len(d.get("reached",[]))
            exits=d.get("conditional_exits",[])
            if len(set(exits))!=len(exits):
                raise ValueError("duplicate conditional exits")
            for k in exits:
                r=d["reasons"][k]
                if not r.get("literal") or k not in d["paths"] or d["links"][k] is not None:
                    raise ValueError("conditional exit incorrectly promoted")
                a,b=d["domains"][r["domain"]]["after"]
                text=d["views"].get("Static source",result["result"])
                if not (0<=a<b<=len(text)) or not text[a:b].strip():
                    raise ValueError("invalid code after loop")
            calls=d.get("field_calls",[])
            row["field_calls"]=len(calls)
            row["entry_calls"]=sum(r["block"] in d.get("reached",[]) for r in calls)
            row["linked_calls"]=sum(r["block"] in d.get("paths",{}) for r in calls)
            text=d["views"].get("Static source",result["result"])
            row["cross_block_calls"]=sum(len(set(r["support_blocks"]))>1 for r in calls)
            row["calls_with_writes"]=sum(bool(r["table_writes"] or r["possible_writes"]) for r in calls)
            predecessors={k:set() for k in d.get("blocks",{})}
            for k in predecessors:
                for target in d["links"][k] or ():
                    predecessors[target].add(k)
            roots={r["key"] for r in d.get("inputs",[])+d.get("closures",[])}
            variants=d.get("join_calls",[])
            row["join_variants"]=len(variants)
            row["join_sites"]=len({tuple(r["span"]) for r in variants})
            deep=[r for r in variants if "route" in r]
            row["multi_sites"]=len({tuple(r["span"]) for r in deep})
            row["multi_variants"]=len(deep)
            row["multi_skipped"]=d.get("deep_skipped",0)
            row["distinct_calls"]=len({tuple(r["span"]) for r in calls+variants})
            row["join_skipped"]=d.get("join_skipped",0)
            for r in calls+variants:
                lo,hi=d["block_spans"][r["block"]]
                a,b=r["span"]
                trail=[r["block"]]
                seen=set(trail)
                edge=r.get("edge")
                if edge and (edge[0] not in predecessors[edge[1]] or len(predecessors[edge[1]])<2):
                    raise ValueError("invalid incoming edge")
                if "route" in r:
                    route=r["route"]
                    if route[-1]!=r["block"] or len(set(route))!=len(route) or route[0] not in r["support_blocks"]:
                        raise ValueError("invalid upstream route")
                    pairs=list(zip(route,route[1:]))
                    if any(t in roots or k not in predecessors[t] for k,t in pairs):
                        raise ValueError("invalid upstream edge")
                    if [[k,t] for k,t in pairs if len(predecessors[t])>1]!=r["joins"] or len(r["joins"])<2:
                        raise ValueError("unverified join sequence")
                    trail=list(reversed(route))
                crossed=False
                if "route" in r:
                    crossed=True
                while "route" not in r and trail[-1] not in roots:
                    if edge and trail[-1]==edge[1]:
                        parent=edge[0]
                        crossed=True
                    elif len(predecessors[trail[-1]])==1:
                        parent=next(iter(predecessors[trail[-1]]))
                    else:
                        break
                    if parent in seen:
                        break
                    trail.append(parent)
                    seen.add(parent)
                order={k:i for i,k in enumerate(reversed(trail))}
                if edge and (not crossed or not any(k in order and order[k]<order[edge[1]] for k in r["support_blocks"])):
                    raise ValueError("unsubstantiated incoming path")
                last=None
                if len(r["support_blocks"])!=len(r["support"]) or r["support_blocks"][-1]!=r["block"]:
                    raise ValueError("missing register owner")
                for k,(u,v) in zip(r["support_blocks"],r["support"]):
                    if k not in order or last and order[k]<order[last]:
                        raise ValueError("unrelated register path")
                    start,end=d["block_spans"][k]
                    if k!=last:
                        prev=start
                    last=k
                    if not prev<=u<v<=end:
                        raise ValueError("invalid register source")
                    prev=v
                if not r["support"][-1][0]<=a<b<=prev:
                    raise ValueError("missing call in related lines")
                if not lo<=a<b<=hi or r["via"] not in text[a:b] or any(n<1 for n in r["reads"]):
                    raise ValueError("invalid field call location")
            row["mixed_exits"]=len(d.get("may_exit",{}))
            for k in d.get("may_exit",{}):
                if not d["links"][k] or d["graph"]["exit"].get(k)!=0:
                    raise ValueError("missing conditional successor")
            row["exit_candidates"]=len(exits)
            row["direct_exits"]=[key for key in exits if key in d["reached"]]
            row["entry_unknown"]=sum(key in d.get("reasons",{}) for key in d.get("reached",[]))
            row["deferred"]=len(d.get("closures",[]))
            row["possible"]=len(d.get("possible",d.get("reached",[])))
            row["origins"]=dict(Counter(v["initial"] for v in d.get("reasons",{}).values() if "initial" in v))
            row["writes"]=sum(sum(v.values()) for v in d.get("writes",{}).values())
            row["indirect"]=sum(sum(v.values()) for v in d.get("indirect",{}).values())
            paths=d.get("paths",{})
            row["path_targets"]=len(paths)
            for key,item in paths.items():
                parent=item["parent"]
                if parent is None:
                    if key not in row["input_blocks"]+[d.get("entry")] or item["distance"]!=0:
                        raise ValueError("invalid path root")
                elif parent not in paths or item["distance"]!=paths[parent]["distance"]+1:
                    raise ValueError("invalid predecessor")
                elif item["closure"]:
                    if not any(c["key"]==key and c["from"]==parent for c in d.get("closures",[])):
                        raise ValueError("invalid closure edge")
                elif key not in (d["links"][parent] or []):
                    raise ValueError("invalid path edge")
            if d.get("inputs") and set(paths)!=set(d.get("possible",d["reached"])):
                raise ValueError("path index and block filter disagree")
            if d.get("reasons") and len(d["reasons"])!=row["unknown"]:
                raise ValueError("missing unresolved reason")
            row["guards"]=len(d.get("cases",[]))
            row["fragments"]=len(d.get("fragments",{}))
            row["ranges"]=len(d.get("routes",[]))
            row["numeric_routes"]=sum(bool(r["values"]) for r in d.get("routes",[]))
            row["terminal_routes"]=sum(bool(r["terminal"]) for r in d.get("routes",[]))
            row["cycles"]=len(d.get("graph",{}).get("cycles",{}))
            row["preview"]=sum(bool(v.get("domain")) for v in d.get("reasons",{}).values())
            row["causes"]=dict(Counter(v["reason"] for v in d.get("reasons",{}).values()))
            keys=d.get("methods",d.get("blocks",{}))
            for name,targets in d.get("links",{}).items():
                if name not in keys or any(k not in keys for k in targets or []):
                    raise ValueError("dangling reference")
            for ref in d.get("inputs",[])+d.get("closures",[]):
                if ref["key"] not in keys or ("from" in ref and ref["from"] not in keys):
                    raise ValueError("missing dispatch block")
            for route in d.get("routes",[]):
                if len(route["values"])!=len(route["targets"]) or any(i<0 or i>=len(d["routes"]) for i in route["targets"]):
                    raise ValueError("inconsistent route")
            if d.get("entry") and d["entry"] not in keys:
                raise ValueError("missing entry")
            row["plugin_ms"]=round(1000*(monotonic()-started_at))
            if graphs:
                row["graph"]=graph_stats(data.decode("utf-8-sig"),result)
    except (ValueError,subprocess.TimeoutExpired,OSError,RecursionError) as exc:
        row["error"]=str(exc)[:160]
    row["ms"]=round(1000*(monotonic()-started_at))
    return row


def markdown(rows):
    def total(key):
        return sum(r.get(key,0) for r in rows if "error" not in r)

    lines=[
        "# luaRE 정적 분석 결과", "",
        f"입력 {len(rows)}개 · 처리 오류 {sum('error' in r for r in rows)}개 · 출력 변경 {total('changed')}개",
        "","대상을 실행하지 않고 기본 정적 플러그인만 적용했다. 출력 변경에는 서식 변경도 포함된다.",
        "구간은 외부 메서드의 정수 조건 후보다. 블록은 숫자 분기 트리에서 찾은 구간이다.",
        "순환은 알려진 간선으로 연결된 순환 성분 수다. 실제 진입 여부와 원본 복원 여부는 검증하지 않았다.",
        "시간은 프로세스 시작부터 결과 검증까지 잰 값이다. 그래프 비교를 켠 경우 그래프 계산도 포함한다.",
        f"플러그인 합계 {total('plugin_ms')/1000:.2f}초 · 전체 합계 {total('ms')/1000:.2f}초", "",
        "| 파일 | 결과 | 변경 | 상수 / 참조 | 블록 / 미해결 | 구간 / 숫자 / 반환 | 순환 | 조각 | 조건 구간 | ms |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        name=row["file"].replace("|","&#124;")
        if "error" in row:
            error=" ".join(row["error"].split()).replace("|","&#124;")
            lines.append(f"| {name} | 오류 {error} | | | | | | | | {row['ms']} |")
            continue
        lines.append(f"| {name} | {row['kind']} | {'예' if row['changed'] else '—'} | "
                     f"{row['constants']} / {row['lookups']} | {row['blocks']} / {row['unknown']} | "
                     f"{row['ranges']} / {row['numeric_routes']} / {row['terminal_routes']} | "
                     f"{row['cycles']} | {row['fragments']} | {row['guards']} | {row['ms']} |")
    lines.extend(["", f"상수 후보 {total('constants')}개 · 참조 {total('lookups')}개",
                  f"블록 {total('blocks')}개 · 미해결 {total('unknown')}개 · 가정값 미리보기 가능 {total('preview')}개",
                  f"정수 구간 {total('ranges')}개 · 숫자 전이 {total('numeric_routes')}개 · 반환 {total('terminal_routes')}개",""])
    if any(row.get("methods") for row in rows):
        lines.extend(["## 메서드 참조", "",
                      "호출 열은 코드에서 확인한 참조 위치의 수다. 지역 별칭을 통한 호출도 포함한다.",
                      "경로 후보 열은 메서드 참조를 따라가며 시작 메서드에서 연결되는 메서드 수다.", "",
                      "| 파일 | 메서드 | 호출 | 지역 별칭 경유 | 필드 쓰기 | 경로 후보 |",
                      "|---|---|---|---|---|---|"])
        for row in rows:
            if row.get("methods") and "error" not in row:
                name=row["file"].replace("|","&#124;")
                lines.append(f"| {name} | {row['methods']} | {row['calls']} | {row['indirect']} | {row['writes']} | {row['path_targets']} |")
        lines.append("")
    if any(row.get("input_blocks") for row in rows):
        lines.extend(["## 시작 지점 후보", "",
                      "숫자 인자에서 출발해 정적으로 알려진 연결만 따라갔다. 함수 생성은 호출을 보장하지 않는다.",
                      "조건부 이탈은 고정 필드 조회 결과가 nil 또는 false이고 블록이 정상 종료되는 경우다. 필드의 현재 값은 미확정이다.", "",
                      "| 파일 | 시작 블록 | 직접 연결 / 미해결 | 함수 생성 | 함수 후보 포함 | 초기 인자 추적 | 조건부 이탈 (직접 / 함수 포함) |",
                      "|---|---|---|---|---|---|---|"])
        for row in rows:
            if row.get("input_blocks") and "error" not in row:
                name=row["file"].replace("|","&#124;")
                lines.append(f"| {name} | {', '.join(row['input_blocks'])} | {row['entry_reached']} / {row['entry_unknown']} | "
                             f"{row['deferred']} | {row['possible']} | {sum(row['origins'].values())} | {len(row['direct_exits'])} / {row['exit_candidates']} |")
        lines.append("")
    if total("field_calls"):
        lines.extend(["## 필드에서 가져온 함수 호출 후보", "",
                      "알려진 경로에서 필드 조회와 호출을 연결했다. 실제로 호출됐는지는 확인하지 않았다.",
                      "시작점 연결은 함수 참조 포함에, 함수 참조 포함은 전체에 포함된다. 마지막 두 열은 전체 중 해당 조건을 만족하는 위치 수다.", "",
                      "| 파일 | 시작점 연결 | 함수 참조 포함 | 전체 | 이전 블록 참조 | 쓰기 후보 포함 |", "|---|---|---|---|---|---|"])
        for row in rows:
            if row.get("field_calls") and "error" not in row:
                name=row["file"].replace("|","&#124;")
                lines.append(f"| {name} | {row['entry_calls']} | {row['linked_calls']} | {row['field_calls']} | {row['cross_block_calls']} | {row['calls_with_writes']} |")
        lines.append("")
    if total("join_variants"):
        lines.extend(["## 합류 전 입력", "",
                      "같은 호출 위치에서 여러 후보가 나올 수 있다. 위의 호출 수에 더하지 않는다. 순환과 탐색 한도로 건너뛴 연결은 마지막 열에서 따로 집계한다.", "",
                      "| 파일 | 합류 전 입력이 있는 위치 | 경로 후보 | 건너뛴 연결 |", "|---|---|---|---|"])
        for row in rows:
            if row.get("join_variants") and "error" not in row:
                name=row["file"].replace("|","&#124;")
                lines.append(f"| {name} | {row['join_sites']} | {row['join_variants']} | {row['join_skipped']} |")
        lines.append("")
    if total("multi_variants"):
        lines.extend(["## 연속 합류", "",
                      "동일 위치에서 같은 대입문을 참조하는 경로는 대표 경로만 표시한다. 마지막 열은 깊이 또는 작업량 제한으로 중단된 탐색 수다.", "",
                      "| 파일 | 기본 위치 | 연속 합류 위치 | 중복 제거 후 전체 | 입력 후보 | 탐색 제한 |",
                      "|---|---|---|---|---|---|"])
        for row in rows:
            if row.get("multi_variants") and "error" not in row:
                name=row["file"].replace("|","&#124;")
                lines.append(f"| {name} | {row['field_calls']} | {row['multi_sites']} | {row['distinct_calls']} | {row['multi_variants']} | {row['multi_skipped']} |")
        lines.append("")
    if any("graph" in row for row in rows):
        lines.extend(["## 정적 그래프 비교", "",
                      "입력의 줄 기반 그래프와 플러그인 결과의 그래프를 비교했다. 메서드와 조각은 각각 만든 그래프의 합계다.",
                      "익명 함수에는 탐색용 이름을 붙였다. 그래프 크기로 복원 정확도를 판단할 수 없다.", "",
                      "| 파일 | 대상 | 원본 문장 / 블록 / 연결 | 결과 문장 / 블록 / 연결 |",
                      "|---|---|---|---|"])
        for row in rows:
            graph=row.get("graph")
            if not graph:
                continue
            original,preview=(" / ".join(map(str,graph[k])) for k in ("original","preview"))
            name=row["file"].replace("|","&#124;")
            lines.append(f"| {name} | {graph['group']} | {original} | {preview} |")
        lines.append("")
    return "\n".join(lines)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder",type=Path)
    parser.add_argument("--graphs",action="store_true",help="compare static graphs for the input and preview")
    parser.add_argument("--report",type=Path,help="write a Markdown summary")
    args=parser.parse_args()
    folder=args.folder
    if args.report and args.report.suffix.lower()!=".md":
        parser.error("report must have a .md extension")
    files=sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in (".lua",".luau"))
    if not files:
        parser.error("no Lua files")
    rows=[inspect(p,args.graphs) for p in files]
    if args.report:
        args.report.write_text(markdown(rows),encoding="utf-8")
    print(json.dumps(rows,indent=2))
    sys.exit(int(any("error" in row for row in rows)))
