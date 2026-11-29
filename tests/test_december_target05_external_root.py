"""F1/F3 exact fixed root; files and effects stay under pytest's TEMP root."""
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import os
import pytest

from knowledge_index import gemini_diagnostic_controls as c
from runtime_orchestration import december_demo_entry as entry
from test_knowledge_december_debug_budget import (
    bounded,query_counting,counting,offline_sdk,target,scope_for,
    test_new_target04_budget_guard_native_mock_pipeline as run_mock_pipeline,
)
from test_knowledge_december_wire_v3 import scope_v3,candidate_bytes


@pytest.fixture(autouse=True)
def sealed(offline_sdk):
    yield
    assert offline_sdk.blocked_calls==[]


@pytest.fixture
def isolated_roots(bounded,tmp_path,monkeypatch):
    old=tmp_path/'historical-source-fixture';new=tmp_path/'target05-source-fixture'
    old.mkdir();new.mkdir()
    original=c.DECEMBER_EXTERNAL_ROOT
    for name in c.DECEMBER_EXTERNAL_NAMES:
        (old/name).write_bytes((original/name).read_bytes())
        (new/name).write_bytes(candidate_bytes(name))
    monkeypatch.setattr(c,'DECEMBER_EXTERNAL_ROOT',old)
    monkeypatch.setattr(c,'DECEMBER_TARGET05_EXTERNAL_ROOT',new)
    record=target(bounded,1);scope=scope_v3(bounded,record)
    scope.matches_record(record,bounded['risk_value'])
    return bounded,record,scope,old,new


def test_fixed_root_loader_locks_import_workspace_and_mock_pipeline_agree(bounded,tmp_path,monkeypatch):
    opened=[];compiled=[];loaded=[]
    locked=entry._locked_source;compile_accepted=entry._compile_accepted
    generation=entry.AdmittedDecemberExecution.generation_config
    knowledge=entry.AdmittedDecemberExecution.knowledge_config
    @contextmanager
    def observe_lock(path):
        opened.append(path)
        with locked(path) as data:yield data
    def observe_compile(name,data,path):
        compiled.append(Path(path))
        return compile_accepted(name,data,path)
    def observe_generation(ctx):
        loaded.append(ctx.external_root)
        return generation(ctx)
    def observe_knowledge(ctx):
        loaded.append(ctx.external_root)
        cfg=knowledge(ctx)
        assert cfg.authority_store_path=='var/knowledge_index/knowledge.sqlite3'
        assert cfg.chroma_path=='var/knowledge_index/chroma'
        return cfg
    monkeypatch.setattr(entry,'_locked_source',observe_lock)
    monkeypatch.setattr(entry,'_compile_accepted',observe_compile)
    monkeypatch.setattr(entry.AdmittedDecemberExecution,'generation_config',observe_generation)
    monkeypatch.setattr(entry.AdmittedDecemberExecution,'knowledge_config',observe_knowledge)
    run_mock_pipeline(bounded,monkeypatch,tmp_path,1)
    root=c.DECEMBER_TARGET05_EXTERNAL_ROOT
    assert root.is_relative_to(tmp_path)
    assert {p.parent for p in opened}=={root} and len(opened)==5
    assert {p.parent for p in compiled}=={root} and set(loaded)=={root}
    workspace=root/'runs'/('protected-'+c.DECEMBER_DEBUG_TARGETS[1])
    assert (workspace/'result.html').is_file()
    assert not list((c.DECEMBER_EXTERNAL_ROOT/'runs').iterdir())


@pytest.mark.parametrize('name',sorted(c.DECEMBER_EXTERNAL_NAMES))
def test_wrong_actual_file_hash_stops_before_external_code_or_dispatch(isolated_roots,monkeypatch,name):
    f,record,scope,old,new=isolated_roots
    (new/name).write_bytes((new/name).read_bytes()+b'\nSYNTHETIC_BYTE_DRIFT')
    safety=SimpleNamespace(demo_execution_scope=lambda _:scope)
    monkeypatch.setattr(c,'load_live_binding',lambda:SimpleNamespace(record=record))
    monkeypatch.setattr(c,'load_live_safety_artifact',lambda:safety)
    monkeypatch.setattr(entry,'_compile_accepted',lambda *_:pytest.fail('drift reached external import'))
    with pytest.raises(c.DiagnosticDenied,match='hash mismatch'):entry.execute_from_host()
    assert not (new/'runs').exists() and not (old/'runs').exists()


@pytest.mark.parametrize('mode',['historical','arbitrary','traversal'])
def test_wrong_target05_path_rejected_by_native_scope(isolated_roots,mode):
    f,record,scope,old,new=isolated_roots
    root=old if mode=='historical' else new.parent/'arbitrary' if mode=='arbitrary' else new/'..'/'target05-source-fixture'
    altered=replace(scope,external_files=tuple(replace(v,path=str(root/Path(v.path).name)) for v in scope.external_files))
    with pytest.raises(c.DiagnosticDenied):altered.matches_record(record,f['risk_value'])


def test_no_environment_path_override_or_target04_cross_root(isolated_roots,monkeypatch):
    f,record,scope,old,new=isolated_roots
    monkeypatch.setenv('DECEMBER_EXTERNAL_ROOT',str(old))
    monkeypatch.setenv('DECEMBER_TARGET05_EXTERNAL_ROOT',str(old))
    assert c.december_external_root(record.campaign_id)==new
    first=target(f);legacy=scope_for(f,first)
    assert {Path(v.path).parent for v in legacy.external_files}=={old}
    assert c.december_external_root(first.campaign_id)==old


def test_missing_target05_config_never_falls_back_to_historical(isolated_roots):
    f,record,scope,old,new=isolated_roots
    # All deletions here affect dedicated temporary fixture bytes only.
    (new/'generation-demo.json').unlink()
    ctx=entry.AdmittedDecemberExecution(SimpleNamespace(record=record),None,scope,{},entry._SEAL)
    from llm_generation.config import GenerationConfigError
    with pytest.raises(GenerationConfigError):ctx.generation_config()
    assert (old/'generation-demo.json').is_file()


def test_target05_workspace_is_fresh_and_reparse_guard_preserved(isolated_roots,monkeypatch):
    f,record,scope,old,new=isolated_roots
    ctx=entry.AdmittedDecemberExecution(SimpleNamespace(record=record),None,scope,{},entry._SEAL)
    path=ctx.workspace
    assert path==new/'runs'/('protected-'+record.campaign_id) and not path.exists()
    assert not (old/'runs').exists()
    # Synthetic path observation; no real symlink or authority is created.
    (new/'runs').mkdir()
    original=Path.is_symlink
    monkeypatch.setattr(Path,'is_symlink',lambda p:p==new/'runs' or original(p))
    with pytest.raises(c.DiagnosticDenied,match='reparse'):ctx.workspace


def test_target05_source_read_lock_and_file_identity_check(isolated_roots):
    _,_,_,_,new=isolated_roots
    p=new/'offline_ports.py';before=p.read_bytes()
    with entry._locked_source(p) as data:
        assert data==before
        with pytest.raises(OSError):
            with p.open('ab') as stream:stream.write(b'UNREACHABLE')
    assert p.read_bytes()==before


def test_final_guard_rejects_changed_external_acceptance(isolated_roots,monkeypatch):
    f,record,scope,old,new=isolated_roots
    binding=SimpleNamespace(record=record)
    fields={'artifact_revision':c.DEMO_QUERY_RISK_REVISION}
    safety=SimpleNamespace(fields=fields)
    ctx=entry.AdmittedDecemberExecution(binding,safety,scope,{},entry._SEAL)
    changed=replace(scope,external_files=tuple(replace(v,sha256='0'*64)
        if Path(v.path).name=='demo.py' else v for v in scope.external_files))
    monkeypatch.setattr(c,'load_live_binding',lambda:binding)
    monkeypatch.setattr(c,'load_live_safety_artifact',lambda:SimpleNamespace(
        fields=fields,demo_execution_scope=lambda _:changed))
    monkeypatch.setattr(c,'inspect_december_execution_ledger',lambda *a,**k:pytest.fail('changed authority reached ledger eligibility'))
    with pytest.raises(c.DiagnosticDenied,match='protected December execution changed'):
        ctx.guard('BEFORE_GENERATION')


def test_partial_target05_workspace_stops_without_retry_or_new_files(isolated_roots,monkeypatch):
    import sys
    f,record,scope,old,new=isolated_roots
    ctx=entry.AdmittedDecemberExecution(SimpleNamespace(record=record),None,scope,{},entry._SEAL)
    ctx.workspace.mkdir(parents=True)
    monkeypatch.setattr(ctx,'guard',lambda phase:None)  # labelled offline context, no authority publication
    monkeypatch.syspath_prepend(str(new))
    monkeypatch.delitem(sys.modules,'offline_ports',raising=False)
    monkeypatch.setitem(sys.modules,'target05_partial_fixture',None)
    module=entry._compile_accepted('target05_partial_fixture',(new/'demo.py').read_bytes(),str(new/'demo.py'))
    with pytest.raises(ValueError,match='UNKNOWN'):
        module.run_protected(ctx)
    assert list(ctx.workspace.iterdir())==[]
    assert not (old/'runs').exists()
