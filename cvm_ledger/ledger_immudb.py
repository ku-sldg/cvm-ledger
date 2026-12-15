"""
immudb backend for the ledger.

Keys and canonical values are those of `ledger.py`; a batch goes in with one
`ExecAll` (atomic) carrying a `keyMustNotExist` precondition for every key
it writes, so append-only is enforced by the server as well as here. Reads
use `verifiedGet` with a persistent client state so the client checks the
server's inclusion and consistency proofs itself. A SQL table,
`attestation_records`, mirrors every record for external `immuclient`/SQL
readers; it is a convenience view and `rebuild_mirror()` regenerates it from
the KV history, so the KV side alone is the ledger.

Bootstrap (database + non-admin user) is `ImmudbLedger.bootstrap(...)`,
also `python -m cvm_ledger.ledger_immudb bootstrap`.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from .config import LedgerConfig
from .ledger import (
    RECORD_PREFIXES,
    DuplicateNonceError,
    Ledger,
    LedgerError,
    Receipt,
    key_for,
    parse_record,
    BlobStore,
)

MIRROR_TABLE = "attestation_records"
# immudb caps indexed key sizes: the longest key is ~140 bytes (`judged_by/<64 hex>/<64 hex>`)
MIRROR_DDL = f"""CREATE TABLE IF NOT EXISTS {MIRROR_TABLE} (
  key VARCHAR[160], kind VARCHAR[16], role VARCHAR[16], protocol_id VARCHAR[96],
  input_bid VARCHAR[64], passed BOOLEAN,
  assurance VARCHAR[16], blob_sha256 VARCHAR[64],
  prov VARCHAR[8], cvm_version VARCHAR[32],
  created_at VARCHAR[32], content_sha256 VARCHAR[64], PRIMARY KEY key)"""
MIRROR_INDEXES = (
    f"CREATE INDEX IF NOT EXISTS ON {MIRROR_TABLE}(input_bid)",
    f"CREATE INDEX IF NOT EXISTS ON {MIRROR_TABLE}(protocol_id, created_at)",
)
_COLS = ("key", "kind", "role", "protocol_id", "input_bid", "passed",
         "assurance", "blob_sha256", "prov", "cvm_version", "created_at", "content_sha256")
# immudb-py cannot bind a NULL parameter: records without a verdict omit `passed`
MIRROR_UPSERT = (f"UPSERT INTO {MIRROR_TABLE}({', '.join(_COLS)}) VALUES "
                 f"({', '.join('@' + c for c in _COLS)})")
_COLS_NO_VERDICT = tuple(c for c in _COLS if c != "passed")
MIRROR_UPSERT_NO_VERDICT = (f"UPSERT INTO {MIRROR_TABLE}({', '.join(_COLS_NO_VERDICT)}) VALUES "
                            f"({', '.join('@' + c for c in _COLS_NO_VERDICT)})")


def _client_module():
    try:
        from immudb import ImmudbClient
        from immudb.datatypes import KeyValue
        from immudb.rootService import PersistentRootService
    except ImportError as e:  # pragma: no cover
        raise LedgerError("immudb-py is not installed (pip install 'cvm-ledger[immudb]')") from e
    return ImmudbClient, KeyValue, PersistentRootService


def mirror_row(key: str, rec: Any, blobs: BlobStore) -> Dict[str, Any]:
    d = rec.to_dict()
    passed: Optional[bool] = None
    input_bid = ""
    if rec.kind == "bundle" and d.get("verdict"):
        passed = d["verdict"].get("passed")
    if rec.kind == "bundle" and d.get("inputs"):
        input_bid = d["inputs"][0].get("bid") or ""
    if rec.kind == "judged_by":
        input_bid = d.get("bid") or ""
    if rec.kind == "blessing":
        input_bid = d.get("bundle_bid") or ""
    if rec.kind == "nonce_reuse":
        input_bid = d.get("bid") or ""
    prov, cvm_version = "", ""
    if rec.kind == "bundle":
        view = blobs.prov_view(rec)
        prov = "true" if view is not None else "false"
        if view is not None:
            cvm_version = view.cvm_version
    return {
        "key": key, "kind": rec.kind, "role": d.get("role") or "",
        "protocol_id": d.get("protocol_id") or "", "input_bid": input_bid, "passed": passed,
        "assurance": rec.assurance if rec.kind == "bundle" else "",
        "blob_sha256": (d.get("blob") or {}).get("blob_sha256") or "", "prov": prov, "cvm_version": cvm_version,
        "created_at": d.get("created_at") or "", "content_sha256": rec.content_sha256(),
    }


class ImmudbLedger(Ledger):
    def __init__(self, config: LedgerConfig, client: Any = None, login: bool = True):
        self.config = config
        ImmudbClient, KeyValue, PersistentRootService = _client_module()
        self._KeyValue = KeyValue
        state_dir = Path(os.path.expanduser(config.state_dir))
        self.blobs = BlobStore(state_dir / config.blob_dir)
        if client is None:
            state_dir.mkdir(parents=True, exist_ok=True)
            state_file = state_dir / f"immudb_state_{config.host}_{config.port}_{config.db}"
            client = ImmudbClient(f"{config.host}:{config.port}", rs=PersistentRootService(str(state_file)))
        self.client = client
        if login:
            if not config.password:
                raise LedgerError("immudb password not set (CVM_LEDGER_IMMUDB_PASSWORD or LedgerConfig.password)")
            try:
                self.client.login(config.user, config.password, database=config.db.encode())
            except Exception as e:
                raise LedgerError(f"immudb login failed for {config.user}@{config.db}: {e}") from e
        self._ensure_mirror()

    @classmethod
    def bootstrap(cls, config: LedgerConfig, admin_password: str = "immudb", admin_user: str = "immudb") -> None:
        """Create the database and a read/write non-admin user (idempotent)."""
        ImmudbClient, _KeyValue, _Prs = _client_module()
        from immudb.datatypes import ReadWrite

        admin = ImmudbClient(f"{config.host}:{config.port}")
        admin.login(admin_user, admin_password)
        dbs = {d.databaseName if hasattr(d, "databaseName") else str(d) for d in admin.databaseList()}
        if config.db not in dbs:
            admin.createDatabase(config.db.encode())
        try:
            admin.createUser(config.user, config.password, ReadWrite, config.db.encode())
        except Exception as e:  # exists already: grant on the (possibly new) database instead
            if "already" not in str(e).lower() and "exists" not in str(e).lower():
                raise
            from immudb.grpc import schema_pb2

            admin.changePermission(schema_pb2.GRANT, config.user, config.db, ReadWrite)
        # immudb 1.11: changePermission resets the user's SQL privileges on its other databases; restore them all
        for u in admin.listUsers().userlist.users:
            if u.user.decode() == config.user:
                for p in u.permissions:
                    if p.permission >= ReadWrite:
                        admin.useDatabase(p.database.encode())
                        admin.sqlExec(f"GRANT ALL PRIVILEGES ON DATABASE {p.database} TO USER {config.user}")
        admin.logout()

    # -- SQL mirror -----------------------------------------------------------

    def _ensure_mirror(self) -> None:
        try:
            self.client.sqlExec(MIRROR_DDL)
            for stmt in MIRROR_INDEXES:
                self.client.sqlExec(stmt)
        except Exception as e:
            raise LedgerError(f"could not create the SQL mirror table: {e}") from e

    def _mirror(self, rows: List[Dict[str, Any]]) -> None:
        for row in rows:
            if row.get("passed") is None:
                self.client.sqlExec(MIRROR_UPSERT_NO_VERDICT, {k: v for k, v in row.items() if k != "passed"})
            else:
                self.client.sqlExec(MIRROR_UPSERT, row)

    def rebuild_mirror(self) -> int:
        n = 0
        for _tx, key, rec in self.history():
            self._mirror([mirror_row(key, rec, self.blobs)])
            n += 1
        return n

    def mirror_query(self, sql: str, params: Optional[dict] = None) -> list:
        return self.client.sqlQuery(sql, params or {})

    # -- Ledger ---------------------------------------------------------------

    def exists(self, key: str) -> bool:
        try:
            return key.encode() in self.client.getAll([key.encode()])
        except Exception:
            return False

    def get_record(self, key: str) -> Optional[Any]:
        try:
            resp = self.client.verifiedGet(key.encode())
        except Exception:
            return None
        if not getattr(resp, "verified", True):
            raise LedgerError(f"verifiedGet of {key}: proof did not verify")
        return parse_record(json.loads(resp.value))

    def tx_of(self, key: str) -> Optional[int]:
        try:
            return int(self.client.verifiedGet(key.encode()).id)
        except Exception:
            return None

    def _exec_all(self, keys: List[str], records: List[Any]) -> int:
        """One atomic ExecAll with `keyMustNotExist` on every key: immudb-py
        1.5 does not expose preconditions, so the request is built on the stub."""
        from immudb.grpc import schema_pb2

        ops = [schema_pb2.Op(kv=schema_pb2.KeyValue(key=k.encode(), value=r.canonical()))
               for k, r in zip(keys, records)]
        pre = [schema_pb2.Precondition(keyMustNotExist=schema_pb2.Precondition.KeyMustNotExistPrecondition(key=k.encode()))
               for k in keys]
        req = schema_pb2.ExecAllRequest(Operations=ops, noWait=False, preconditions=pre)
        header = self.client._stub.ExecAll(req)
        return int(header.id)

    def _write_batch(self, records: List[Any]) -> Receipt:
        if not records:
            raise LedgerError("empty batch")
        keys = [key_for(r) for r in records]
        try:
            tx = self._exec_all(keys, records)
        except Exception as e:
            if "precondition" in str(e).lower():
                raise DuplicateNonceError(f"immudb refused the batch: a key already exists ({e})") from e
            raise LedgerError(f"immudb ExecAll failed: {e}") from e
        verified = False
        try:
            resp = self.client.verifiedGet(keys[0].encode())
            verified = bool(getattr(resp, "verified", True)) and int(resp.id) == tx
        except Exception as e:
            raise LedgerError(f"post-write verification failed: {e}") from e
        try:  # a derived view; a failure here never undoes the KV tx
            self._mirror([mirror_row(k, r, self.blobs) for k, r in zip(keys, records)])
        except Exception as e:
            sys.stderr.write(f"[cvm-ledger] SQL mirror write failed (KV tx {tx} stands): {e}\n")
        return Receipt(tx=tx, keys=keys, verified=verified)

    def history(self) -> Iterator[Tuple[int, str, Any]]:
        last = int(self.client.currentState().txId)
        for tx in range(1, last + 1):
            try:
                keys = self.client.txById(tx) or []
            except Exception:
                continue
            for key in keys:
                try:
                    k = bytes(key).decode("utf-8")
                except UnicodeDecodeError:
                    continue  # SQL-internal entries carry binary keys
                if not k.startswith(RECORD_PREFIXES):
                    continue
                try:
                    resp = self.client.verifiedGetAt(bytes(key), atTx=tx)
                except Exception:
                    continue
                yield tx, k, parse_record(json.loads(resp.value))

    def scan_prefix(self, prefix: str) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        try:
            found = self.client.scan(b"", prefix.encode(), False, 1000)
        except Exception:
            return out
        for k, v in found.items():
            out[k.decode()] = parse_record(json.loads(v))
        return out

    def db_name(self) -> str:
        return self.config.db

    def state(self) -> dict:
        st = self.client.currentState()
        return {"kind": "immudb", "db": self.config.db, "tx_id": int(st.txId), "tx_hash_hex": bytes(st.txHash).hex()}


def open_ledger(config: LedgerConfig) -> Ledger:
    """The configured backend: a FileLedger when `ledger_dir` is set, else immudb."""
    if config.ledger_dir:
        from .ledger import FileLedger

        return FileLedger(config.ledger_dir)
    return ImmudbLedger(config)


def _main(argv: List[str]) -> int:
    if len(argv) >= 1 and argv[0] == "bootstrap":
        cfg = LedgerConfig()
        ImmudbLedger.bootstrap(cfg, admin_password=os.environ.get("IMMUDB_ADMIN_PASSWORD", "immudb"))
        print(f"bootstrapped database '{cfg.db}' and user '{cfg.user}' on {cfg.host}:{cfg.port}")
        return 0
    print("usage: python -m cvm_ledger.ledger_immudb bootstrap", file=sys.stderr)
    return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(_main(sys.argv[1:]))
