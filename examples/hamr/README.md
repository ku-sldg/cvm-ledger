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

A project supplies only its instance file, which a tool derives:
[../isolette/instance.yaml](../isolette/instance.yaml) is the isolette's.

**Status.** Drafts. Nothing reads these files yet: the tools that derive an
instance file, concretize the templates and check conformance are not built,
and neither are the region-aware companions `protocols.yaml` names. The
running isolette example still uses the earlier per-project
`examples/isolette/artifacts.yaml`.
