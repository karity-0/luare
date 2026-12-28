"""Local provenance for calls via field reads. Does not evaluate Lua."""
from dataclasses import dataclass
import re

from dispatch_context import content, direct_calls, unwrap

KEYWORDS=set("and break do else elseif end false for function goto if in local nil not or repeat return then true until while".split())


@dataclass(frozen=True)
class Origin:
    kind: str
    value: str
    lines: tuple



def register_inputs(ctx, node, private):
    """Find register reads, excluding lexical field names and nested functions."""
    stack=[node]
    while stack:
        n=stack.pop()
        if n.type in ("function_definition","function_declaration","comment"):
            continue
        if n.type=="identifier":
            name=ctx.text(n)
            if name in private:
                yield name
        elif n.type in ("dot_index_expression","method_index_expression"):
            stack.extend(content(n)[:1])
        elif n.type=="field" and n.child_by_field_name("name") and n.children[0].type=="identifier":
            stack.extend(content(n)[1:])
        else:
            stack.extend(n.named_children)


def statement_inputs(ctx, node, definitions, private):
    return {definitions[k] for k in register_inputs(ctx,node,private) if k in definitions}


def slice_sites(items, dependencies, limit=96):
    """Collect the original statements supporting one call, in source order."""
    pending=list(items)
    chosen=set()
    while pending and len(chosen)<limit:
        i=pending.pop()
        if i in chosen:
            continue
        chosen.add(i)
        pending.extend(dependencies[i]-chosen)
    return sorted(chosen),any(i not in chosen for i in pending)


def trace_segments(ctx,nodes,links,roots,private,limit):
    """Trace unique-predecessor paths. Forks share only immutable statement IDs.
    A field path names the earlier read. Neither the original receiver nor
    the field value is guaranteed to be unchanged by the time of the call.
    """
    env={}
    rows=[]
    definitions={}
    dependencies=[]
    spans=[]
    owners=[]
    tables={}
    last_write={}
    table_writes=set()
    possible_writes=set()
    fields={}
    versions={}
    local_scope=False

    def clear():
        definitions.clear()
        env.clear()
        tables.clear()
        last_write.clear()
        versions.clear()
        fields.clear()

    def statements():
        incoming={k:set() for k in nodes}
        for key in nodes:
            for target in links[key] or ():
                incoming[target].add(key)
        starts=[k for k in nodes if k in roots or len(incoming[k])!=1]
        visited=set()
        for start in starts:
            clear()
            pending=[(start,None)]
            while pending:
                key,saved=pending.pop()
                if saved is not None:
                    clear()
                    for data,snapshot in zip((env,definitions,tables,last_write),saved):
                        data.update(snapshot)
                visited.add(key)
                for stmt in content(nodes[key]):
                    yield key,stmt
                yield key,None
                children=[k for k in dict.fromkeys(links[key] or ())
                          if k not in roots and len(incoming[k])==1]
                if not children:
                    continue
                if len(children)>1:
                    live=set(tables.values())
                    snapshot=(env.copy(),definitions.copy(),tables.copy(),
                              {obj:last_write[obj] for obj in live if obj in last_write})
                    pending.extend((k,snapshot) for k in reversed(children[1:]))
                pending.append((children[0],None))
        # Isolated cycles have no established entry. Analyze leaves separately.
        for key in nodes:
            if key not in visited:
                clear()
                for stmt in content(nodes[key]):
                    yield key,stmt
                yield key,None

    def field_id(node):
        if node.type not in ("bracket_index_expression","dot_index_expression"):
            return
        parts=content(node)
        if len(parts)!=2:
            return
        base,field=map(unwrap,parts)
        if base.type!="identifier":
            return
        root=ctx.text(base)
        if root in tables:
            return
        if node.type=="dot_index_expression":
            key=("string",ctx.text(field))
        elif field.type=="identifier":
            symbol=ctx.text(field)
            key=("register",symbol,versions.get(symbol))
        elif field.type in ("string","number") and field.end_byte-field.start_byte<=130:
            raw=ctx.text(field)
            if field.type=="string" and raw[:1] in ('"',"'"):
                key=("string",raw[1:-1])
            else:
                key=(field.type,raw)
        else:
            return
        return root,versions.get(root),key

    def inputs_for(node):
        items=statement_inputs(ctx,node,definitions,private)
        for k in register_inputs(ctx,node,private):
            obj=tables.get(k)
            if obj in last_write:
                items.add(last_write[obj])
        if fields:
            pending=[node]
            while pending:
                part=pending.pop()
                if part.type in ("function_definition","function_declaration","comment"):
                    continue
                earlier=fields.get(field_id(part))
                if earlier is not None:
                    items.add(earlier)
                pending.extend(part.named_children)
        return items

    def origin(node,depth=0):
        if depth>10:
            return
        node=unwrap(node)
        line=node.start_point[0]+1
        if node.type=="identifier":
            return env.get(ctx.text(node))
        if node.type=="string":
            text=ctx.text(node)
            if text[:1] in ('"',"'") and re.fullmatch(r"[A-Za-z0-9_]{1,100}",text[1:-1]):
                return Origin("key",text[1:-1],(line,))
            return
        if node.type not in ("dot_index_expression","bracket_index_expression"):
            return
        children=content(node)
        if len(children)!=2:
            return
        base,field=map(unwrap,children)
        if node.type=="dot_index_expression":
            key=Origin("key",ctx.text(field),())
        else:
            key=origin(field,depth+1)
        if not key or key.kind!="key":
            return
        prev=origin(base,depth+1)
        if prev and prev.kind=="path":
            root,lines=prev.value,prev.lines
        elif base.type=="identifier":
            root,lines=ctx.text(base),()
        else:
            return
        if len(root)>240 or len(lines)>24:
            return
        name=key.value
        tail="."+name if name.isidentifier() and name not in KEYWORDS else '["'+name+'"]'
        return Origin("path",root+tail,tuple(dict.fromkeys(lines+key.lines+(line,))))

    for key,original in statements():
        if original is None:
            fields.clear()
            versions.clear()
            # A local declared in a leaf can shadow an outer register.
            if local_scope:
                clear()
                local_scope=False
            continue
        stmt=original
        if stmt.type=="variable_declaration":
            local_scope=True
            parts=content(stmt)
            if len(parts)!=1:
                clear()
                continue
            stmt=parts[0]
            if stmt.type=="variable_list":
                for n in content(stmt):
                    definitions.pop(ctx.text(n),None)
                    env.pop(ctx.text(n),None)
                    tables.pop(ctx.text(n),None)
                    versions[ctx.text(n)]=original.start_byte
                continue
        if stmt.type not in ("assignment_statement","function_call","return_statement"):
            clear()
            continue
        index=len(spans)
        owners.append(key)
        spans.append(list(ctx.span(original)))
        dependencies.append(set())
        for call in direct_calls(stmt):
            target=call.child_by_field_name("name")
            args=call.child_by_field_name("arguments")
            if not target or not args:
                continue
            path=origin(target)
            if not path or path.kind!="path":
                continue
            argtext=ctx.text(args)
            if len(argtext)>240:
                argtext=argtext[:237]+"…"
            items,truncated=slice_sites(inputs_for(call),dependencies,95)
            items.append(index)
            support=[spans[i] for i in items]
            rows.append(dict(block=key,support_blocks=[owners[i] for i in items],
                             possible_writes=[j for j,i in enumerate(items) if i in possible_writes],
                             table_writes=[j for j,i in enumerate(items) if i in table_writes],
                             support=support,truncated=truncated,path=path.value,via=ctx.text(target)[:120],args=argtext,
                             span=list(ctx.span(call)),line=call.start_point[0]+1,
                             reads=list(path.lines)))
            if len(rows)>=limit:
                return sorted(rows,key=lambda r:r['span'][0])
        if stmt.type!="assignment_statement":
            continue
        pair=content(stmt)
        if len(pair)!=2:
            clear()
            continue
        # Evaluate the right side against the previous register versions.
        lhs,rhs=map(content,pair)
        writes={}
        dependencies[index]=inputs_for(pair[1])
        updated={}
        touched=set()
        stores=[]
        for target in lhs:
            if target.type not in ("dot_index_expression","bracket_index_expression"):
                continue
            slot=field_id(target)
            if slot is not None:
                stores.append(slot)
                dependencies[index].update(inputs_for(target))
            base=unwrap(content(target)[0])
            if base.type=="identifier" and ctx.text(base) in tables:
                touched.add(tables[ctx.text(base)])
                dependencies[index].update(inputs_for(target))
        for slot in stores:
            fields[slot]=index
            possible_writes.add(index)
        for obj in touched:
            table_writes.add(index)
            last_write[obj]=index
        for i,n in enumerate(lhs):
            if n.type!="identifier":
                continue
            name=ctx.text(n)
            versions[name]=original.start_byte
            if name in private:
                obj=None
                if i<len(rhs) and name not in writes:
                    value=unwrap(rhs[i])
                    if value.type=="table_constructor":
                        obj=value.start_byte
                    elif value.type=="identifier":
                        obj=tables.get(ctx.text(value))
                updated[name]=obj
                writes[name]=origin(rhs[i]) if i<len(rhs) and name not in writes else None
        for k,obj in updated.items():
            if obj is None:
                tables.pop(k,None)
            else:
                tables[k]=obj
        env.update(writes)
        for name in writes:
            definitions[name]=index
    return sorted(rows,key=lambda r:r['span'][0])


def trace_joins(ctx,nodes,links,roots,private,limit):
    """Analyze each incoming edge separately, without multiplying successive joins.

    A candidate must use an earlier statement from the selected incoming arm.
    Stop at independent entries. On a back edge only visit each block once.
    """
    incoming={k:[] for k in nodes}
    for key in nodes:
        for target in dict.fromkeys(links[key] or ()):
            incoming[target].append(key)
    variants=[]
    budget=6*sum(n.end_byte-n.start_byte+1 for n in nodes.values())
    skipped=0
    for join,preds in incoming.items():
        if join in roots or len(preds)<2:
            continue
        # The region ends before the next join or independently seeded block.
        region={}
        pending=[join]
        while pending:
            key=pending.pop()
            if key in region:
                continue
            region[key]=nodes[key]
            pending.extend(t for t in links[key] or () if t not in roots and len(incoming[t])==1)
        cost=sum(n.end_byte-n.start_byte+1 for n in region.values())
        for pred in preds:
            if budget<cost or len(variants)>=limit:
                skipped+=1
                continue
            arm=[]
            seen=set()
            key=pred
            while key not in seen and key not in region:
                arm.append(key)
                seen.add(key)
                if key in roots or len(incoming[key])!=1 or len(arm)>=32:
                    break
                key=incoming[key][0]
            tail=region
            back=pred in region
            if back:
                # Rotate the loop at this edge. The predecessor is now an
                # input, so stop before reaching that block a second time.
                if pred==join:
                    skipped+=1
                    continue
                arm=[pred]
                seen={pred}
                tail={}
                pending=[join]
                while pending:
                    k=pending.pop()
                    if k==pred or k in tail:
                        continue
                    tail[k]=nodes[k]
                    pending.extend(t for t in links[k] or () if t in region)
            size=sum(n.end_byte-n.start_byte+1 for n in tail.values())+sum(nodes[k].end_byte-nodes[k].start_byte+1 for k in arm)
            if size>budget:
                skipped+=1
                continue
            budget-=size
            subset={k:nodes[k] for k in reversed(arm)}
            subset.update(tail)
            edges={k:[t for t in links[k] or () if t in tail and t!=join] for k in tail}
            edges.update({k:[next_key] for k,next_key in zip(arm, [join]+arm[:-1])})
            rows=trace_segments(ctx,subset,edges,{arm[-1]},private,4096)
            for row in rows:
                if row["block"] not in tail or seen.isdisjoint(row["support_blocks"]):
                    continue
                if len(variants)>=limit:
                    skipped+=1
                    break
                row["edge"]=[pred,join]
                row["back_edge"]=back
                variants.append(row)
    return variants,skipped


def reverse_effects(ctx,block,private):
    """Summarize register reads once for all incoming paths."""
    records=[]
    for stmt in reversed(content(block)):
        if stmt.type=="variable_declaration":
            # Do not pass a shadowed name into a different lexical scope.
            break
        if stmt.type not in ("assignment_statement","function_call","return_statement"):
            break
        reads=set()
        for call in direct_calls(stmt):
            reads.update(register_inputs(ctx,call,private))
        writes=set()
        values=set()
        if stmt.type=="assignment_statement":
            parts=content(stmt)
            if len(parts)!=2:
                break
            lhs,rhs=parts
            writes={ctx.text(n) for n in content(lhs) if n.type=="identifier"} & private
            values=set(register_inputs(ctx,rhs,private))
        if reads or writes:
            records.append((reads,writes,values))
    return records


def trace_multiple_joins(ctx,nodes,links,roots,private,limit):
    """Look back from uses. Replay only simple paths with upstream definitions."""
    from collections import deque
    incoming={k:[] for k in nodes}
    for key in nodes:
        for target in dict.fromkeys(links[key] or ()):
            incoming[target].append(key)
    # Equivalent routes often differ only in register moves irrelevant to
    # this call. Preserve scope boundaries, table writes and control effects.
    def barrier(block):
        for stmt in content(block):
            if stmt.type!="assignment_statement":
                return True
            parts=content(stmt)
            if len(parts)!=2 or any(t.type!="identifier" for t in content(parts[0])):
                return True
        return False

    barriers={k for k,n in nodes.items() if barrier(n)}
    replayed={}
    records={k:reverse_effects(ctx,n,private) for k,n in nodes.items()}
    # A function parameter may never have a register definition upstream.
    # A monotone union is sufficient to rule out such dead searches, even
    # inside loops. No definition is treated as a concrete value here.
    assigned={k:set().union(*(writes for _,writes,_ in effects)) for k,effects in records.items()}
    names=set().union(*assigned.values())
    reaching={k:0 for k in nodes}
    bits={}
    if len(names)<=1024:
        bits={name:1<<i for i,name in enumerate(sorted(names))}
        changes=deque((k,sum(bits[x] for x in values)) for k,values in assigned.items() if values)
        fuel=32*len(nodes)
        while changes and fuel:
            fuel-=1
            source,mask=changes.popleft()
            for child in links[source] or ():
                diff=mask & ~reaching[child]
                if diff and child not in roots:
                    reaching[child]|=diff
                    changes.append((child,diff))
        if changes:
            bits.clear()

    def upstream(key,wanted):
        if not bits:
            return wanted & names
        return {name for name in wanted if reaching[key] & bits.get(name,0)}

    sizes={k:n.end_byte-n.start_byte+1 for k,n in nodes.items()}
    budget=10*sum(sizes.values())
    variants=[]
    queue=deque()
    unique={}
    cut=0
    for target,effects in records.items():
        if target in roots:
            continue
        wanted=set()
        for reads,writes,values in effects:
            if wanted & writes:
                wanted.difference_update(writes)
                wanted.update(values)
            wanted.update(reads)
        wanted=upstream(target,wanted)
        if wanted:
            queue.append(((target,),(),wanted,(target,)))
    steps=0
    while queue:
        path,choices,wanted,relevant=queue.popleft()
        key=path[0]
        parents=incoming[key]
        steps+=1
        if steps>max(256,32*len(nodes)) or len(variants)>=limit:
            cut+=1+len(queue)
            break
        if len(path)>=48 or (len(choices)>=4 and len(parents)>1):
            cut+=1
            continue
        for parent in parents:
            if parent in path:
                continue
            route=(parent,)+path
            joins=(((parent,key),)+choices if len(parents)>1 else choices)
            before=wanted.copy()
            changed=False
            for _,writes,values in records[parent]:
                if before & writes:
                    changed=True
                    before.difference_update(writes)
                    before.update(values)
            before=upstream(parent,before)
            signature=(parent,)+relevant if changed or parent in barriers else relevant
            if before and parent not in roots and incoming[parent]:
                if len(queue)<8192:
                    queue.append((route,joins,before,signature))
                else:
                    cut+=1
            if not changed or len(joins)<2:
                continue
            if signature in replayed:
                for previous in replayed[signature]:
                    previous["equivalent"]=previous.get("equivalent",1)+1
                continue
            cost=sum(sizes[k] for k in route)
            if cost>budget:
                cut+=1
                continue
            budget-=cost
            replayed[signature]=[]
            chain={a:[b] for a,b in zip(route,route[1:])}
            chain[route[-1]]=[]
            subset={k:nodes[k] for k in route}
            for row in trace_segments(ctx,subset,chain,{parent},private,4096):
                if row["block"]!=route[-1] or parent not in row["support_blocks"]:
                    continue
                identity=(tuple(row["span"]),row["path"],tuple(map(tuple,row["support"])),
                          tuple(row["table_writes"]),tuple(row["possible_writes"]),row["truncated"])
                if identity in unique:
                    previous=unique[identity]
                    replayed[signature].append(previous)
                    previous["equivalent"]=previous.get("equivalent",1)+1
                    continue
                unique[identity]=row
                replayed[signature].append(row)
                row["edge"]=list(joins[-1])
                row["joins"]=[list(pair) for pair in joins]
                row["route"]=list(route)
                variants.append(row)
                if len(variants)>=limit:
                    return variants,cut+1+len(queue)
    return variants,cut
