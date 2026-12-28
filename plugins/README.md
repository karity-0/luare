# luaRE local plugins

Each plugin lives in its own directory and provides `plugin.json`. The manifest
must contain `id`, `name`, and an `entrypoint` path. Optional `options` are
rendered as checkboxes in the Plugins workspace.

luaRE invokes the entrypoint in a separate Python process:

```text
python plugin.py REQUEST_JSON RESULT_JSON
```

The request contains `source_path` and an `options` object. The plugin writes
either `{"result": "...", "details": {...}}` or `{"error": "..."}` to the
result path. Plugins execute local code with the current user's permissions, so
install only trusted plugins.

## Bundled Lua Deobfuscator

The desktop app uses a per-job snapshot in its temporary directory. The job
number prevents a late response from replacing results after a file change.
The result details may include a view dictionary, method or block text, links
and metrics. The UI displays these as plain text. A missing link list denotes
an unresolved destination, while an empty block successor list denotes an exit.

Design references used for independent implementations include the
[Prometheus-DeobfuscatorV2 pass pipeline](https://github.com/0x251/Prometheus-DeobfuscatorV2/blob/main/src/deob/pipeline.lua),
its [constant array stage description](https://github.com/0x251/Prometheus-DeobfuscatorV2),
the [Luraph v15.1 analysis project](https://github.com/ServerDeadd/Luraph-v15.1-Deobfuscator)
and the [Luraph v15/v14 analysis framework](https://github.com/larpcorrupt/luraph-v15-v14.x-deobfuscator).
The plugin keeps static views and partial observations distinct. These projects
are not runtime dependencies. No downloaded scripts or external harnesses are
run by the default plugin.

### Static result fields

- `blocks` and `methods` have named keys. `routes` uses zero-based array
  indices for targets. Each guard is a half-open integer interval. A missing
  lower or upper bound is unbounded on that side.
- `graph.cycles` groups members of cyclic strongly connected components.
  `graph.exit` and `graph.pending` map keys to shortest known distances.
  A missing key means no path was established over the reported edges.
- `reasons` identifies unresolved assignments. A domain references a sorted
  list of interval boundaries for user-supplied hypothetical values.
- `spans` contains half-open Unicode code point offsets in the plugin input.
  In `cases`, each span refers to the formatted source or fragment identified
  by `origin`. A null span means that no clause matched the interval.
- A block in `may_exit` can leave the loop or jump to one of its numeric
  targets. Its exit distance is zero. Lua treats numeric zero as true.
- `conditional_exits` lists reachable candidates for the **Conditional exits**
  view. Each preview assumes a particular field read yields nil or false
  and the remaining block completes. **After loop** selects the original
  tail of the loop in the transformed source. These previews do not add
  known edges, run callbacks, or modify a patch.
- **Field calls** follows literal field names through uncaptured registers
  along unique-predecessor paths. Forks use independent register snapshots.
  The baseline starts fresh at joins and candidate entries. The paths describe earlier field reads.
  Values may have changed before the call. Entries are in source order.
  Select a row or search by name to jump to the field reads or call.
  **Related lines** follows register definitions backwards, showing up to
  96 original statements. The parallel `support_blocks` list identifies
  each statement's block. `table_writes` marks writes through direct aliases
  of fresh tables. `possible_writes` flags syntactically matching stores in
  the same block. Neither establishes the current value. Other mutations,
  side effects and definitions outside the path can be missing. Never apply this view as a patch.
  `field_calls` is limited to 4096 sites. Each `support` list contains
  half-open Unicode spans in the static result, including the calling
  statement. The `truncated` flag identifies incomplete walks at the cap.

- **Incoming path** switches between independent input slices for a call.
  `join_calls` records each incoming edge separately. Its source span can
  coincide with a baseline call or another candidate. Count unique spans
  for site totals. A candidate can exist without a baseline name when the
  callee depends on the predecessor. **Path to predecessor** ends before
  the selected edge. These are partial graph paths with unverified guards.
  The first pass traces one join at a time, taking at most 32 upstream blocks per arm.
  A loop edge starts at its predecessor and stops before a second visit.
  Independent entries never inherit registers. The pass caps variants at
  2048 and revisited source bytes at six times the combined block sizes per
  dispatcher. `join_skipped` reports edges skipped by limits or self-loops.

- For two to four consecutive joins the analyzer works backwards from
  register uses at calls. It checks candidate assignments by replaying
  only the static data flow on simple paths of at most 48 blocks.
  `route` lists the blocks and `joins` lists all selected incoming edges
  in order. **Path to first block** stops at the start of this sequence.
  Conditions are unverified. Equivalent evidence is shown once with a
  representative path. The `equivalent` count describes matches examined,
  not the number of feasible paths. `deep_skipped` counts searches cut
  short by depth, queue or work limits. Unseen paths can still exist.
