import isolated


class HelpersCases:
    def ui_trace(self,source,**options):
        import json
        rc,out=isolated.collect(b"""
local screen=Instance.new("ScreenGui",game:GetService("CoreGui"))
local function make(label)
    local b=Instance.new("TextButton",screen)
    b.Text=label
    return b
end
""" + source,"logger-linux",**options)
        rows=[json.loads(line) for line in out.splitlines()]
        offers=[x for x in rows if x['event']=='ui_choices']
        return rows,offers[0].get('ui_paths',[]) if offers else []
