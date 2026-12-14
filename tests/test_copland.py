"""Term utilities and protocol directories against real protocol files."""

import json

import pytest

from cvm_ledger.copland import ProtocolRunRequest, inject_asp_args, iter_aspc_bodies, normalize_term
from cvm_ledger.cvm import ProtocolDir


def test_l1a_request_round_trips_through_the_typed_model(temp_control_aadl_slang_l1a_dir):
    request = ProtocolDir.load(temp_control_aadl_slang_l1a_dir).request()
    model = ProtocolRunRequest.model_validate(request)
    assert json.loads(model.model_dump_json(exclude_none=True)) == request


def test_iter_aspc_bodies_counts(temp_control_aadl_slang_l1a_dir, temp_control_aadl_slang_l1b_dir, temp_control_aadl_slang_l2_dir):
    counts = [len(list(iter_aspc_bodies(json.loads((d / "term.json").read_text()))))
              for d in (temp_control_aadl_slang_l1a_dir, temp_control_aadl_slang_l1b_dir, temp_control_aadl_slang_l2_dir)]
    assert counts == [4, 6, 33]


def test_inject_asp_args_by_targ_id_leaves_the_original_untouched(temp_control_aadl_slang_l2_dir):
    term = json.loads((temp_control_aadl_slang_l2_dir / "term.json").read_text())
    asp_args = json.loads((temp_control_aadl_slang_l2_dir / "asp_args.json").read_text())
    injected = inject_asp_args(term, asp_args)
    assert all("asp_targid" in (b.get("ASP_ARGS") or {}) for b in iter_aspc_bodies(injected))
    assert all("ASP_ARGS" not in b for b in iter_aspc_bodies(term))


def test_normalize_term_strips_everything_but_id_and_args(temp_control_aadl_slang_l2_dir):
    proto = ProtocolDir.load(temp_control_aadl_slang_l2_dir)
    for body in iter_aspc_bodies(proto.measurement_term()):
        assert set(body.keys()) <= {"ASP_ID", "ASP_ARGS"}


def test_protocol_dir_request_shape(temp_control_aadl_slang_l2_dir):
    proto = ProtocolDir.load(temp_control_aadl_slang_l2_dir)
    request = proto.request()
    assert request["TYPE"] == "REQUEST" and request["ACTION"] == "RUN" and request["REQ_PLC"] == proto.plc
    ProtocolRunRequest.model_validate(request)
    assert len(list(iter_aspc_bodies(request["TERM"]))) == 33
    assert len(proto.target_records()) == 33
    custom = proto.request(term={"TERM_CONSTRUCTOR": "asp", "TERM_BODY": {"ASP_CONSTRUCTOR": "NULL"}})
    assert custom["TERM"]["TERM_BODY"]["ASP_CONSTRUCTOR"] == "NULL"


def test_protocol_dir_refuses_a_drifted_target_id(temp_control_aadl_slang_l1a_dir, tmp_path):
    import shutil
    copy = tmp_path / "p"
    shutil.copytree(temp_control_aadl_slang_l1a_dir, copy)
    args = json.loads((copy / "asp_args.json").read_text())
    asp_id, targets = next(iter(args.items()))
    targ = next(iter(targets))
    targets[targ]["asp_targid"] = "someone_else"
    (copy / "asp_args.json").write_text(json.dumps(args))
    with pytest.raises(ValueError, match="asp_targid"):
        ProtocolDir.load(copy)
    shutil.copy(temp_control_aadl_slang_l1a_dir / "asp_args.json", copy / "asp_args.json")
    (copy / "term.json").unlink()
    with pytest.raises(FileNotFoundError):
        ProtocolDir.load(copy)
