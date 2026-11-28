import json
import sqlite3
from contextlib import closing

import httpx2
import pytest

from openai_image_mcp import key, ledger, server
from openai_image_mcp.policy import data_dir
from test_budget import MODEL, USAGE, configure
from test_images import fake_response, png_bytes

USER, SERVICE = key.KEYRING_USERNAME, key.KEYRING_SERVICE
ALIAS = f"{USER}@{SERVICE}"
OLD, NEW, ENV = "fixture-private-old", "fixture-private-new", "fixture-private-env"


@pytest.mark.parametrize("flag", [None, "", "0", "true", "yes", "1"])
def test_environment_requires_exact_opt_in_and_empty_store(monkeypatch, flag):
    monkeypatch.setenv("OPENAI_API_KEY", ENV)
    if flag is not None:
        monkeypatch.setenv("OPENAI_IMAGE_MCP_ALLOW_ENV_API_KEY", flag)
    if flag == "1":
        result = key.resolve_api_key()
        assert result.value == ENV and result.source == "environment" and ENV not in repr(result)
        monkeypatch.setenv("OPENAI_API_KEY", "")
        with pytest.raises(key.MissingKeyError):
            key.resolve_api_key()
        monkeypatch.setenv("OPENAI_API_KEY", ENV)
    else:
        with pytest.raises(key.MissingKeyError):
            key.resolve_api_key()
    key.save_api_key(OLD)
    result = key.resolve_api_key()
    assert result.source == "credential_store" and result.value == OLD and OLD not in repr(result)


def test_unavailable_store_never_falls_back(monkeypatch, fake_keyring):
    monkeypatch.setenv("OPENAI_API_KEY", ENV)
    monkeypatch.setenv("OPENAI_IMAGE_MCP_ALLOW_ENV_API_KEY", "1")
    def unavailable(*args):
        raise RuntimeError(OLD)
    monkeypatch.setattr(fake_keyring, "get_password", unavailable)
    for attempt in (key.resolve_api_key, lambda: key.save_api_key(NEW), key.delete_api_key):
        with pytest.raises(key.CredentialStoreError, match="unavailable") as error:
            attempt()
        assert all(secret not in str(error.value) for secret in (OLD, NEW, ENV))


@pytest.mark.parametrize("existing", [False, True])
@pytest.mark.parametrize("fault", ["before_write", "after_write", "bad_readback", "readback_error"])
def test_verified_rollback_even_on_partial_write(monkeypatch, fake_keyring, existing, fault):
    if existing:
        key.save_api_key(OLD)
    write, read = fake_keyring.set_password, fake_keyring.get_password
    pending = False
    def set_password(target, username, value):
        nonlocal pending
        if value == NEW and fault == "before_write":
            raise OSError(NEW)
        write(target, username, value)
        if value == NEW:
            pending = True
            if fault == "after_write":
                raise OSError(NEW)
    def get_password(target, username):
        nonlocal pending
        if pending:
            pending = False
            if fault == "bad_readback":
                return "fixture-unexpected"
            if fault == "readback_error":
                raise OSError(NEW)
        return read(target, username)
    monkeypatch.setattr(fake_keyring, "set_password", set_password)
    monkeypatch.setattr(fake_keyring, "get_password", get_password)
    with pytest.raises(key.CredentialStoreError, match="Previous state verified") as error:
        key.save_api_key(NEW)
    assert OLD not in str(error.value) and NEW not in str(error.value)
    assert fake_keyring.entries == ({SERVICE: (USER, OLD)} if existing else {})


def test_alias_cleanup_failure_restores_single_old_record(monkeypatch, fake_keyring):
    key.save_api_key(OLD)
    remove = fake_keyring.delete_password
    def delete(target, username):
        if target == ALIAS and fake_keyring.entries[SERVICE][1] == NEW:
            raise OSError(NEW)
        remove(target, username)
    monkeypatch.setattr(fake_keyring, "delete_password", delete)
    with pytest.raises(key.CredentialStoreError, match="Previous state verified"):
        key.save_api_key(NEW)
    assert fake_keyring.entries == {SERVICE: (USER, OLD)}


def test_persistent_backend_failure_reports_unverified_recovery(monkeypatch, fake_keyring):
    key.save_api_key(OLD)
    write = fake_keyring.set_password
    def fail(target, user, value):
        if value == NEW:
            write(target, user, value)
        raise OSError(value)
    monkeypatch.setattr(fake_keyring, "set_password", fail)
    with pytest.raises(key.CredentialStoreError, match="recovery could not be verified") as error:
        key.save_api_key(NEW)
    assert not any(value in str(error.value) for value in (NEW, OLD))


def test_remove_distinguishes_absent_from_delete_failure(monkeypatch, fake_keyring):
    assert key.delete_api_key() is False
    key.save_api_key(OLD)
    def fail(*args):
        raise OSError(OLD)
    monkeypatch.setattr(fake_keyring, "delete_password", fail)
    with pytest.raises(key.CredentialStoreError) as error:
        key.delete_api_key()
    assert OLD not in str(error.value)
    assert fake_keyring.entries == {SERVICE: (USER, OLD)}


def test_replace_adopts_legacy_compound_only(fake_keyring):
    fake_keyring.entries[ALIAS] = (USER, OLD)
    assert key.stored_key() == OLD
    key.save_api_key(NEW)
    assert fake_keyring.entries == {SERVICE: (USER, NEW)}
    assert key.delete_api_key() and fake_keyring.entries == {}


@pytest.mark.parametrize("source", ["credential_store", "environment"])
def test_sdk_lookup_and_generation_record_only_source(monkeypatch, tmp_path, source):
    configure(output_dir=str(tmp_path / "out"))
    monkeypatch.setenv("OPENAI_API_KEY", ENV)
    monkeypatch.setenv("OPENAI_IMAGE_MCP_ALLOW_ENV_API_KEY", "1")
    if source == "credential_store":
        key.save_api_key(OLD)
    methods = []
    def respond(transport, request):
        methods.append(request.method)
        assert request.headers["authorization"] == "Bearer " + (OLD if source == "credential_store" else ENV)
        if request.method == "GET":
            return httpx2.Response(200, json={"object": "list", "data": []})
        assert request.url.path == "/v1/images/generations"
        data = fake_response(data=png_bytes((8, 8))).data[0].b64_json
        return httpx2.Response(200, json={"created": 1, "data": [{"b64_json": data}], "usage": USAGE})
    monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", respond)
    server.list_image_models()
    server.generate_image("fixture", model=MODEL, size="1024x1024", quality="low")
    rows = ledger.usage()
    assert methods == ["GET", "POST"] and len(rows) == 2
    assert {(r["operation"], r["key_source"]) for r in rows} == {("models", source), ("generate", source)}
    assert all(secret not in json.dumps(rows) for secret in (OLD, ENV))


def test_legacy_ledger_gains_nullable_source_and_preserves_hold():
    with closing(sqlite3.connect(data_dir() / "usage.sqlite3")) as db:
        db.execute(ledger.SCHEMA.replace(", key_source TEXT", ""))
        assert "key_source" not in {r[1] for r in db.execute("PRAGMA table_info(requests)")}
        db.execute("""INSERT INTO requests (request_id,created,client,operation,model,held,status,confidence)
                      VALUES ('fixture','2026-01-01','antigravity','edit','legacy',1000000000,'pending','unknown')""")
        db.commit()
    first = ledger.usage()[0]
    assert first["request_id"] == "fixture" and first["key_source"] is None and first["held_usd"] == "1"
    assert ledger.usage() == [first] and ledger.budget()["held_usd"] == "1"
