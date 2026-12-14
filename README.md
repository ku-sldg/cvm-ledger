# cvm-ledger

A small command-line tool and Python library that runs Copland protocols on the
CVM and records the resulting evidence bundles in an immudb ledger. It is the
lifecycle-attestation client for HAMR projects, carved out of pybb.

Design and build plan: [docs/design.md](docs/design.md).

Status: step 1 of the build order landed (models, schema v1, file and immudb
ledgers, config, protocol directories). No CLI yet.

```bash
python -m venv .venv && .venv/bin/pip install -e '.[dev,immudb]'
.venv/bin/python -m pytest
```

Configuration is read from `CVM_LEDGER_*` environment variables (see
`cvm_ledger/config.py`); tests start their own immudb when the binary is on
PATH and skip otherwise.
