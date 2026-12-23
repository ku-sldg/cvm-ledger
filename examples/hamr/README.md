# The specification of a HAMR release

The declarations that are blessed once per HAMR release and shared by every
installation of it. They name no project. The design is
[docs/artifact_ontology.md](../../docs/artifact_ontology.md).

| File | What it is |
|---|---|
| `artifacts.yaml` | the kinds of artifact a HAMR Microkit workflow generates or develops, the parties, the tools and their command templates |
| `protocols.yaml` | protocol templates: how each kind is measured and judged, the term of each chain form; no project-specific arguments |
| `judgments.yaml` | judgment templates, one per family |
| `workflow.yaml` | the acts of the process and the judgments each requires |
| `attestation-stack.yaml` | the CVM and ASPs as artifacts; blessed separately, per stack release |
| `tools/derive_instance.py` | the tool of this release that derives a project's instance file from its layout and HAMR's reports |

**Status.** `cvm_ledger/spec.py` reads the first three files and the stack
file; `cvm-ledger concretize` writes a project's protocol directories from
them and an instance file; `cvm-ledger conforms` checks a protocol against
them. `workflow.yaml` is not read by anything yet. Two of the three region
rules of `protocols.yaml` have companions (asp-libs `region_appr`): marker
regions and GUMBO blocks. The third, the code-generation directive, does
not, so `CodegenConfig` is declared and not measured.

A project supplies only its instance file:
[../isolette/instance.yaml](../isolette/instance.yaml) is the isolette's.
