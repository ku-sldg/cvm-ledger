# cvm-ledger

A small command-line tool and Python library that runs Copland protocols on the
CVM and records the resulting evidence bundles in an immudb ledger. It is the
lifecycle-attestation client for HAMR projects, carved out of pybb.

Design and build plan: [docs/design.md](docs/design.md).

Status: steps 1 and 2 of the build order landed. `measure`, `publish`,
`bless`, `provision` and `show` work against the real CVM; `appraise` and
`attest` are step 3.

```bash
cvm-ledger measure   <protocol-dir> [--no-publish [-o <bundle-dir>]]
cvm-ledger publish   <bundle-dir>
cvm-ledger bless     <bid> [--note ...]
cvm-ledger provision <protocol-dir> [--note ...]
cvm-ledger show      <bid>
```

```bash
python -m venv .venv && .venv/bin/pip install -e '.[dev,immudb]'
.venv/bin/python -m pytest
```

Configuration is read from `CVM_LEDGER_*` environment variables (see
`cvm_ledger/config.py`); tests start their own immudb when the binary is on
PATH and skip otherwise.
