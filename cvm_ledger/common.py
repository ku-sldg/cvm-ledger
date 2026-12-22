"""Constants, canonical form and errors shared by the ledger modules."""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any, Dict, Literal

GENESIS = "0" * 64

SIG_ASPS = ("sig", "sig_tpm")

# Nonce ids are static labels fixed by the request shapes (design.md §14):
# a measurement runs over `nonce_evt 1`, an appraisal adds `nonce_evt 2`.
NONCE_BYTES = 32
MEASUREMENT_NONCE_ID = 1
APPRAISAL_NONCE_ID = 2
CHECK_NONCE_ASP = "check_nonce"
RECORDING_APPR = "magic_appr"  # passes whatever it is given: a target under it is recorded, not judged
NONCE_EVT = "<nonce_evt>"  # the layout's label for a nonce slot


def nonce_targid(nonce_id: int) -> str:
    return f"nonce_{nonce_id}"


def canonical_json(obj: Any) -> bytes:
    """The stored form of every record: sorted keys, no whitespace, UTF-8."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


class LedgerError(RuntimeError):
    """Base class for ledger failures."""


class DuplicateNonceError(LedgerError):
    """A bundle id the ledger already holds: a replayed or duplicated package."""


class AlreadyPublishedError(DuplicateNonceError):
    """The same package is already in the ledger: nothing happened."""


class NonceReuseError(DuplicateNonceError):
    """A different package under a nonce already used: the nonce source is
    suspect or this is a replay. `incident_key` names the record of it."""

    def __init__(self, message: str, incident_key: str = ""):
        super().__init__(message)
        self.incident_key = incident_key


class LedgerIntegrityError(LedgerError):
    """The stored ledger does not verify (broken chain, altered value)."""


class EvidenceLayoutError(LedgerError):
    """A package's evidence type cannot be laid out against its session."""
