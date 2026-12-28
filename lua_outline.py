"""Render a per-function outline for static CFGs of parseable Lua.

Anonymous definitions have display-only names. The statement sequence is an
index for navigation, never executable replacement source.
"""
import re


def outline(source, limit=24000):
    import tree_sitter as ts
    import tree_sitter_lua
    from lua_flow import Statement

    # Standalone method excerpts may begin with binding comments.
    prefix = "return " if re.match(r"(?:\s*--[^\n]*\n)*\s*function\s*\(",source) else ""
    data = (prefix+source).encode("utf8")
    parser = ts.Parser(ts.Language(tree_sitter_lua.language()))
    tree = parser.parse(data)
    if tree.root_node.has_error:
        return None
    result=[]
    serial=0
    base="closure_"
    while base in source:
        base="_"+base

    def add(node,text,closing=False):
        if len(result)>=limit:
            raise ValueError("Choose a smaller block or function")
        point=node.end_point if closing else node.start_point
        result.append(Statement(text,point[0]+1))

    def text(node):
        return data[node.start_byte:node.end_byte].decode("utf8")

    def function(node,name,depth):
        args=node.child_by_field_name("parameters")
        if not args:
            raise ValueError("Missing parameters")
        add(node,"local function "+name+text(args))
        emit_block(node.child_by_field_name("body"),depth+1)
        add(node,"end",True)

    def expression(node,depth):
        nonlocal serial
        if not node:
            raise ValueError("Missing expression")
        cursor=node.start_byte
        pieces=[]
        stack=[node]
        while stack:
            child=stack.pop()
            if child.type!="function_definition":
                stack.extend(reversed(child.named_children))
                continue
            serial+=1
            name=base+str(serial)
            function(child,name,depth)
            # Keep parentheses around general expressions. Direct IIFEs use
            # the synthetic callee name so the existing call graph can link it.
            wrapper=child
            while wrapper!=node and wrapper.parent.type=="parenthesized_expression":
                wrapper=wrapper.parent
            if wrapper.parent is None or wrapper.parent.type!="function_call" or wrapper.parent.child_by_field_name("name")!=wrapper:
                wrapper=child
            pieces.append(data[cursor:wrapper.start_byte].decode("utf8"))
            pieces.append(name)
            cursor=wrapper.end_byte
        pieces.append(data[cursor:node.end_byte].decode("utf8"))
        return "".join(pieces)

    def emit_block(block,depth):
        if depth>120:
            raise ValueError("Outline nesting limit")
        if block is None:
            return
        for node in block.named_children:
            kind=node.type
            if kind in ("comment","empty_statement","hash_bang_line"):
                continue
            get=node.child_by_field_name
            if kind=="function_declaration":
                name=get("name")
                if name is None:
                    raise ValueError("Missing function name")
                add(node,data[node.start_byte:get("parameters").end_byte].decode("utf8"))
                emit_block(get("body"),depth+1)
                add(node,"end",True)
            elif kind=="if_statement":
                for arm in [node]+[n for n in node.named_children if n.type in ("elseif_statement","else_statement")]:
                    if arm.type=="else_statement":
                        add(arm,"else")
                        emit_block(arm.child_by_field_name("body"),depth+1)
                    else:
                        test=expression(arm.child_by_field_name("condition"),depth)
                        add(arm,("if " if arm==node else "elseif ")+test+" then")
                        emit_block(arm.child_by_field_name("consequence"),depth+1)
                add(node,"end",True)
            elif kind in ("for_statement","while_statement","do_statement"):
                if kind=="do_statement":
                    head="do"
                elif kind=="for_statement":
                    head="for "+expression(get("clause"),depth)+" do"
                else:
                    head="while "+expression(get("condition"),depth)+" do"
                add(node,head)
                emit_block(get("body"),depth+1)
                add(node,"end",True)
            elif kind=="repeat_statement":
                add(node,"repeat")
                emit_block(get("body"),depth+1)
                add(node,"until "+expression(get("condition"),depth),True)
            else:
                add(node,expression(node,depth))

    emit_block(tree.root_node,0)
    return result
