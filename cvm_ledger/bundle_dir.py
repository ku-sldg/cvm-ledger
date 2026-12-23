"""The bundle directory: one CVM run, as sent and as received, nothing derived.

    <bundle-dir>/
      manifest.json   the manifest exactly as sent to the CVM
      request.json    the ProtocolRunRequest exactly as sent
      response.json   the CVM's stdout verbatim
      bundle.json     {protocol_id, measured_at, tool_version, role[, judged, against]}
      specification.json  optional: the specification the measurement ran under, with its root bindings
      appraisal/      optional: the appraisal of this measurement, itself a bundle dir
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import List, Literal, Optional

from pydantic import BaseModel, model_validator

from .common import LedgerError, utc_now
from .config import tool_version
from .ledger import GoldenProvenance

FILES = ("manifest.json", "request.json", "response.json", "bundle.json")
APPRAISAL_SUBDIR = "appraisal"
SPECIFICATION_FILE = "specification.json"


class BundleMeta(BaseModel):
    protocol_id: str
    measured_at: str
    tool_version: str = ""
    role: Literal["measurement", "appraisal"] = "measurement"
    judged: Optional[str] = None  # appraisal: the bid it judged
    against: Optional[List[GoldenProvenance]] = None  # appraisal: where each golden came from, one entry per reference

    @model_validator(mode="after")
    def _links(self) -> "BundleMeta":
        if self.role == "appraisal" and not (self.judged and self.against):
            raise ValueError("an appraisal bundle names the bid it judged and where its goldens came from")
        if self.role == "measurement" and (self.judged or self.against):
            raise ValueError("a measurement bundle has no judged or against")
        return self


class Bundle(BaseModel):
    """A bundle directory's contents, on disk or not yet."""

    manifest: dict
    request: dict
    response: dict
    meta: BundleMeta
    path: Optional[str] = None
    appraisal: Optional["Bundle"] = None
    specification: Optional[str] = None  # measurement: the archived specification it ran under

    @classmethod
    def of_run(cls, protocol_id: str, manifest: dict, request: dict, response: dict,
               role: str = "measurement", judged: Optional[str] = None,
               against: Optional[List[GoldenProvenance]] = None, specification: Optional[str] = None) -> "Bundle":
        meta = BundleMeta(protocol_id=protocol_id, measured_at=utc_now(), tool_version=tool_version(),
                          role=role, judged=judged, against=against)
        return cls(manifest=manifest, request=request, response=response, meta=meta, specification=specification)

    @classmethod
    def load(cls, path: str | Path) -> "Bundle":
        base = Path(path)
        missing = [f for f in FILES if not (base / f).is_file()]
        if missing:
            raise LedgerError(f"{base} is not a bundle directory: missing {', '.join(missing)}")
        try:
            parts = {f: json.loads((base / f).read_text()) for f in FILES}
        except ValueError as e:
            raise LedgerError(f"{base}: {e}") from e
        meta = BundleMeta.model_validate(parts["bundle.json"])
        b = cls(manifest=parts["manifest.json"], request=parts["request.json"],
                response=parts["response.json"], meta=meta, path=str(base),
                specification=(base / SPECIFICATION_FILE).read_text() if (base / SPECIFICATION_FILE).is_file() else None)
        if (base / APPRAISAL_SUBDIR).is_dir():
            b.appraisal = cls.load(base / APPRAISAL_SUBDIR)
            if b.appraisal.meta.role != "appraisal":
                raise LedgerError(f"{base / APPRAISAL_SUBDIR} is not an appraisal bundle")
        return b

    def write(self, path: str | Path) -> Path:
        base = Path(path)
        base.mkdir(parents=True, exist_ok=True)
        for name, obj in (("manifest.json", self.manifest), ("request.json", self.request),
                          ("response.json", self.response), ("bundle.json", self.meta.model_dump(exclude_none=True))):
            (base / name).write_text(json.dumps(obj, indent=1) + "\n")
        if self.specification is not None:
            (base / SPECIFICATION_FILE).write_text(self.specification)
        self.path = str(base)
        if self.appraisal is not None:
            self.appraisal.write(base / APPRAISAL_SUBDIR)
        return base

    @property
    def payload(self) -> list:
        p = self.response.get("PAYLOAD")
        if not self.response.get("SUCCESS") or not isinstance(p, list):
            raise LedgerError(f"response carries no package: {str(p)[:200]}")
        return p

    @property
    def session(self) -> dict:
        return self.request["ATTESTATION_SESSION"]
