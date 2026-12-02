"""Public read-only opening never initializes, migrates or mutates a store."""
import hashlib
import sqlite3
import pytest
from incident_management import SqliteIncidentStore,IncidentDomainError

def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()

def test_existing_public_read_and_write_refusal(tmp_path):
    p=tmp_path/'incident.sqlite'
    SqliteIncidentStore(str(p)).close()
    before=digest(p)
    with SqliteIncidentStore(str(p),read_only=True) as store:
        assert store.get_rca_relationship('missing') is None
        assert store.get_incident('missing') is None
        with pytest.raises(IncidentDomainError):
            with store._transaction() as tx:
                tx._connection.execute('DELETE FROM incident_store_metadata')
    assert digest(p)==before

def test_read_only_never_creates_missing_file(tmp_path):
    p=tmp_path/'missing.sqlite'
    with pytest.raises(FileNotFoundError):SqliteIncidentStore(str(p),read_only=True)
    assert not p.exists()

def test_read_only_does_not_migrate_old_schema(tmp_path):
    p=tmp_path/'old.sqlite';SqliteIncidentStore(str(p)).close()
    with sqlite3.connect(p) as db:db.execute('UPDATE incident_store_metadata SET schema_version=3')
    before=digest(p)
    with pytest.raises(IncidentDomainError):SqliteIncidentStore(str(p),read_only=True)
    assert digest(p)==before

def test_read_only_flag_is_explicit_boolean(tmp_path):
    with pytest.raises(TypeError):SqliteIncidentStore(str(tmp_path/'unused'),read_only='true')
