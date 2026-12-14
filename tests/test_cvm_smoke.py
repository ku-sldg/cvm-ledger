"""The real CVM end to end: measure, publish, bless, show, provision, through
the CLI with a FileLedger. Needs the built `cvm` and the ASP binaries."""

import json
import os
import shutil

import pytest

from cvm_ledger.cli import main
from cvm_ledger.config import CvmConfig
from cvm_ledger.ledger import FileLedger

from helpers import FIXTURES, bare_protocol_dir

pytestmark = pytest.mark.cvm


@pytest.fixture
def env(tmp_path, monkeypatch):
    cfg = CvmConfig()
    if not os.path.isfile(cfg.cvm_binary) or not os.path.isfile(os.path.join(cfg.asp_bin, "generate_nonce")):
        pytest.skip("CVM binary or ASP binaries not built")
    monkeypatch.setenv("CVM_LEDGER_FILE", str(tmp_path / "ledger.jsonl"))
    monkeypatch.setenv("CVM_LEDGER_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("CVM_LEDGER_IMMUDB_PASSWORD", "unused")
    proto = bare_protocol_dir(FIXTURES / "temp_control_aadl_slang_l1a", tmp_path / "l1a")
    return {"proto": str(proto), "ledger": tmp_path / "ledger.jsonl", "tmp": tmp_path}


def test_measure_publish_bless_show_provision(env, capsys):
    out = env["tmp"] / "bd"
    assert main(["measure", env["proto"], "--no-publish", "-o", str(out)]) == 0
    assert capsys.readouterr().out.strip() == str(out)
    assert sorted(p.name for p in out.iterdir()) == ["bundle.json", "manifest.json", "request.json", "response.json"]
    resp = json.loads((out / "response.json").read_text())
    assert resp["SUCCESS"] and resp["PAYLOAD"][0]["RawEv"]
    assert not env["ledger"].exists()

    assert main(["publish", str(out)]) == 0
    bid = capsys.readouterr().out.strip()
    assert len(bid) == 64
    led = FileLedger(env["ledger"])
    rec = led.get(bid)
    assert rec.assurance == "signed+nonce" and rec.protocol_id == "l1a" and rec.rawev_count == len(resp["PAYLOAD"][0]["RawEv"])

    assert main(["publish", str(out)]) == 2  # the same package again
    assert "already in the ledger" in capsys.readouterr().err

    assert main(["bless", bid, "--note", "smoke"]) == 0
    assert capsys.readouterr().out.strip() == f"blessing/{bid}"
    assert main(["show", bid]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["blessed"]["note"] == "smoke" and shown["prov"]["cvm_version"]
    # the executor, every dispatched ASP and the four inputs, as the CVM measured them
    assert {"self", "version", "asp:generate_nonce", "asp:hashfile", "input:manifest", "input:session", "input:term", "input:evidence"} <= set(shown["prov"]["values"])

    assert main(["provision", env["proto"]]) == 0
    bid2 = capsys.readouterr().out.strip()
    assert bid2 != bid
    led = FileLedger(env["ledger"])
    assert led.latest_blessing("l1a").bundle_bid == bid2 and len(led.blessings("l1a")) == 2
    assert main(["provision", env["proto"], "--no-publish"]) == 2
    assert "refused" in capsys.readouterr().err

    assert main(["measure", env["proto"]]) == 0
    bid3 = capsys.readouterr().out.strip()
    assert FileLedger(env["ledger"]).get(bid3).role == "measurement"
    assert main(["show", "0" * 64]) == 2
