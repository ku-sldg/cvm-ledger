# Replies to Will's review of copland-spec#5

Edit freely. Each section is one inline reply; the heading names the comment
it answers and is not posted. I post the body text as written after you
confirm, once the branches are pushed so the code they refer to is visible.

## 1. Built_In_Params.v:35, "cross-repo documentation"

Agreed, dropped.

## 2. JSON_Canonical.v:23, "should be in rocq-json"

Agreed and moved: ku-sldg/rocq-json PR (canonical form, the sorting lemmas,
idempotence, `canonical_string`), as 0.7.0.

## 3. Event_System.v:78, "don't want an always-error case in the core"

Agreed.  `prov` is no longer a constructor of `Term`. `eval`,
`events`, `typeof` and `typeof_fix` are back to the five core forms with no
error arm. `Prov_Elab.v` defines a surface type `STerm` (the five forms plus
`sprov`) and a total `elab : STerm -> Term`; the Term JSON decoder parses
the surface grammar and elaborates, so request types and the wire format are
unchanged, and no STerm reaches the core; only its elaboration does.

## 4. Prov_Elab.v:79, "what is `stack_beside (measure (strip_prov t'))` doing?"

I changed the names of some functions to clarify.  

The semantics of this line is: 1) make sure we don't have duplicate measurements of the cvm stack and its inputs in an elaborated Term (`strip_sprov`), 2) Insert ASP provenance measurements before ASP invocations (`asp_prov`), and 3) add ONE cvm stack/inputs measurement out front (`cvm_prov`).  A new lemma makes sure sprov is idempotent under elab: `elab_nested`:
`elab (sprov (sprov t)) = elab (sprov t)`.

## 5. TypeSys.v:1377, "I would like typing rules"

After moving to the surface STerm approach, the need for a typing rule goes away.  

If needed, a proposed "derived" rule was added in a new file  (`Prov_Typing.v`,
`tc_prov`): with the built-in `prov:*` fragment in the context, a block over
`t` types to `split_evt (prov_stack_evt p) e'` whenever the measured core
term types to `e'`. It falls out of `tc_bseq` and `tc_extend_in_none`, which
is the point of making `prov` sugar: the core rules already cover it.

I'm not sure if this derived rule buys anything, but maybe you had something else in mind for the type system?

## 6. Built_In_Params.v:62, "why so many names?"

Trimmed to the ids, the arg keys, and two builders: `prov_input_params which` names which request document a `prov:input` slot digests, `prov_asp_params a` names which binary a `prov:asp` slot digests. The strings are argument values carried in the term, which the CVM reads at run time to pick the digest (internally rather than invoke an external ASP). `stack_of` turns the slot list into the ASP terms, chained with `bseq right_path`.
