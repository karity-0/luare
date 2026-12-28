"""Summarize known dispatch edges without treating an unknown exit as a return."""
from collections import deque


def summarize(links,may_exit=()):
    """Iterative Kosaraju SCCs and shortest known paths to exit/unknown."""
    incoming = {key: [] for key in links}
    for key, edges in links.items():
        for target in edges or ():
            incoming[target].append(key)

    def distances(seeds):
        hops = dict.fromkeys(seeds, 0)
        queue = deque(hops)
        while queue:
            target = queue.popleft()
            for source in incoming[target]:
                if source not in hops:
                    hops[source] = hops[target] + 1
                    queue.append(source)
        return hops

    visited = set()
    order = []
    for key in links:
        if key in visited:
            continue
        stack = [(key, False)]
        while stack:
            node, done = stack.pop()
            if done:
                order.append(node)
            elif node not in visited:
                visited.add(node)
                stack.append((node, True))
                stack.extend((child, False) for child in links[node] or ())

    visited.clear()
    cycles = {}
    for key in reversed(order):
        if key in visited:
            continue
        stack = [key]
        component = []
        while stack:
            node = stack.pop()
            if node in visited:
                continue
            visited.add(node)
            component.append(node)
            stack.extend(incoming[node])
        if len(component)>1 or key in (links[key] or ()):
            cycles["C"+str(len(cycles)+1)] = component
    return dict(cycles=cycles,
                exit=distances(k for k,v in links.items() if v==[] or k in may_exit),
                pending=distances(k for k,v in links.items() if v is None))


def explain(links,roots,closures=()):
    """Prefer ordinary edges, then fewer closure references, then fewer steps."""
    from heapq import heappop, heappush
    deferred={}
    for row in closures:
        deferred.setdefault(row["from"],[]).append(row["key"])
    queue=[]
    serial=0
    paths={}
    for key in roots:
        serial+=1
        heappush(queue,(0,0,serial,key,None,False))
    while queue:
        jumps,length,_,key,parent,reference=heappop(queue)
        if key in paths or key not in links:
            continue
        paths[key]={"parent":parent,"closure":reference,"distance":length}
        for kind,targets in [(False,links[key]),(True,deferred.get(key))]:
            for child in targets or ():
                if child in paths:
                    continue
                serial+=1
                heappush(queue,(jumps+int(kind),length+1,serial,child,key,kind))
    return paths


def attach(details):
    if details.get("methods") and details.get("entry"):
        details["paths"]=explain(details["links"],[details["entry"]])
    if details.get("inputs"):
        details["paths"]=explain(details["links"],[r["key"] for r in details["inputs"]],details.get("closures",[]))
    if details.get("blocks") and details.get("paths"):
        paths=details["paths"]
        direct=set(details.get("reached",()))
        exits=[key for key,r in details["reasons"].items() if "literal" in r and key in paths]
        if exits:
            details["conditional_exits"]=sorted(exits,key=lambda k:(k not in direct,paths[k]["distance"]))
    routes = details.get("routes")
    if routes:
        links = {str(i): [str(n) for n in r["targets"]] if r["targets"] or r["terminal"] else None
                 for i,r in enumerate(routes)}
        def label(key):
            row = routes[int(key)]
            return row["method"] + " (" + row["guard"] + ")"
    elif details.get("blocks"):
        links = details["links"]
        label = str
    else:
        return
    summary = details["graph"] = summarize(links,details.get("may_exit",{}))
    lines = ["Candidate cycles on known edges", ""]
    for name, nodes in summary["cycles"].items():
        lines.append(name+"   "+", ".join(map(label,nodes)))
    if not summary["cycles"]:
        lines.append("None")
    lines.extend(["", "Shortest known distances in edges   ·   — means no known path", ""])
    for node in links:
        exit_hops = summary["exit"].get(node, "—")
        unknown = summary["pending"].get(node, "—")
        lines.append(f"{label(node)}    exit {exit_hops}    unresolved {unknown}")
    details["views"]["Flow summary"] = "\n".join(lines)
