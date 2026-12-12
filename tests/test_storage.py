"""Tests for storage module."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.encryption import encrypt_password
from app.models import Server
from app.storage import (
    EncryptionUnavailableError,
    SettingsCorruptError,
    find_server,
    get_config_paths,
    get_or_create_encryption_salt,
    is_encryption_enabled,
    load_servers,
    load_settings,
    record_server_use,
    remove_server,
    save_servers,
    save_settings,
    set_server_favorite,
    upsert_server,
)


def test_get_config_paths(temp_config_dir: Path):
    """Test config paths are created correctly."""
    cfg_dir, cfg_file, settings_file = get_config_paths()

    assert cfg_dir.exists()
    assert cfg_file.parent == cfg_dir
    assert settings_file.parent == cfg_dir


def test_load_settings_default(temp_config_dir: Path):
    """Test loading settings returns defaults when file doesn't exist."""
    settings = load_settings()
    assert settings == {"encryption_enabled": False}


def test_load_settings_corrupt_file_raises_loudly(temp_config_dir: Path):
    """A corrupt settings.json must fail loudly, never silently disable encryption.

    Falling back to defaults would flip encryption_enabled to False (later
    saves write plaintext) and mint a fresh salt (orphaning every stored
    ciphertext), so load_settings raises SettingsCorruptError instead.
    """
    # NB: use the fixture dir directly — the imported get_config_paths binding
    # is not the monkeypatched module attribute and would hit the real dir.
    settings_file = temp_config_dir / "settings.json"
    settings_file.write_text("not valid json {{{{", encoding="utf-8")

    with pytest.raises(SettingsCorruptError, match="Settings file is corrupt"):
        load_settings()


def test_load_settings_non_object_json_raises(temp_config_dir: Path):
    """Valid JSON that is not an object is also corrupt settings."""
    settings_file = temp_config_dir / "settings.json"
    settings_file.write_text('["not", "an", "object"]', encoding="utf-8")

    with pytest.raises(SettingsCorruptError, match="must contain a JSON object"):
        load_settings()


def test_save_and_load_settings(temp_config_dir: Path):
    """Test settings persistence."""
    settings = {"encryption_enabled": True, "custom_key": "value"}
    save_settings(settings)

    loaded = load_settings()
    assert loaded == settings


def test_is_encryption_enabled(temp_config_dir: Path):
    """Test encryption status check."""
    assert is_encryption_enabled() is False

    save_settings({"encryption_enabled": True})
    assert is_encryption_enabled() is True


def test_load_servers_empty(temp_config_dir: Path):
    """Test loading servers when file doesn't exist."""
    servers = load_servers()
    assert servers == []

    # Should create empty file on first access
    cfg_file = temp_config_dir / "servers.json"
    assert cfg_file.exists()


def test_save_and_load_servers(temp_config_dir: Path):
    """Test server persistence."""
    servers = [
        Server(name="Server1", host="192.168.1.1", username="user1", password="pass1"),
        Server(name="Server2", host="192.168.1.2", username="user2", key_path="/path/to/key", favorite=True),
    ]

    save_servers(servers)
    loaded = load_servers()

    assert len(loaded) == 2
    assert loaded[0].name == "Server1"
    assert loaded[0].password == "pass1"
    assert loaded[1].name == "Server2"
    assert loaded[1].key_path == "/path/to/key"
    assert loaded[1].favorite is True


def test_load_servers_with_data(servers_json_file: Path):
    """Test loading servers from existing file."""
    servers = load_servers()

    assert len(servers) == 3
    assert servers[0].name == "TestServer1"
    assert servers[0].password == "secret123"
    assert servers[1].key_path == "/home/user/.ssh/id_rsa"


def test_save_servers_encryption(temp_config_dir: Path, mock_ssh_key: Path):
    """Test servers are encrypted when encryption is enabled."""
    save_settings({"encryption_enabled": True})

    servers = [
        Server(name="Server1", host="host1", username="user1", password="plaintext_password"),
    ]

    save_servers(servers)

    # Read raw JSON to check password is encrypted
    cfg_file = temp_config_dir / "servers.json"
    data = json.loads(cfg_file.read_text(encoding="utf-8"))
    saved_password = data["servers"][0]["password"]

    # Password should be encrypted (not plaintext)
    assert saved_password != "plaintext_password"
    assert saved_password.startswith("Z0FBQUFB")  # Fernet token indicator


def test_load_servers_decryption(temp_config_dir: Path, mock_ssh_key: Path):
    """Test servers are decrypted when loaded with encryption enabled."""
    save_settings({"encryption_enabled": True})

    # Manually create encrypted server data using the same salt storage will use
    salt = get_or_create_encryption_salt()
    encrypted_password = encrypt_password("original_password", salt)
    cfg_file = temp_config_dir / "servers.json"
    data = {
        "version": 1,
        "servers": [
            {
                "id": "test-id",
                "name": "Server1",
                "host": "host1",
                "username": "user1",
                "password": encrypted_password,
                "key_path": None,
                "tags": [],
                "notes": None,
                "port": 22,
            }
        ],
    }
    cfg_file.write_text(json.dumps(data), encoding="utf-8")

    # Load and verify decryption
    servers = load_servers()
    assert len(servers) == 1
    assert servers[0].password == "original_password"


def test_load_servers_invalid_token_leaves_encrypted(temp_config_dir: Path, mock_ssh_key: Path):
    """Test that an invalid/corrupted encrypted password is left as-is instead of crashing."""
    save_settings({"encryption_enabled": True})
    get_or_create_encryption_salt()  # ensure salt is persisted

    # Craft a value that passes is_encrypted() heuristic but is not a valid token
    bad_token = "Z0FBQUFB" + "a" * 80
    cfg_file = temp_config_dir / "servers.json"
    data = {
        "version": 1,
        "servers": [
            {
                "id": "test-id",
                "name": "Server1",
                "host": "host1",
                "username": "user1",
                "password": bad_token,
                "key_path": None,
                "tags": [],
                "notes": None,
                "port": 22,
            }
        ],
    }
    cfg_file.write_text(json.dumps(data), encoding="utf-8")

    servers = load_servers()
    assert len(servers) == 1
    assert servers[0].password == bad_token  # unchanged, not silently dropped


def test_save_servers_encryption_key_missing_refuses_plaintext(temp_config_dir: Path, temp_ssh_dir: Path):
    """Encryption enabled + no SSH key: the save must abort, never write plaintext.

    settings.json still claims encryption is on, so writing the password in
    the clear would be a silent secret leak. save_servers raises
    EncryptionUnavailableError before touching servers.json.
    """
    save_settings({"encryption_enabled": True})
    # temp_ssh_dir is empty — no key present, so encrypt_password will raise RuntimeError

    server = Server(name="S", host="h", username="u", password="my_plaintext")

    with pytest.raises(EncryptionUnavailableError, match="in plaintext"):
        save_servers([server])

    cfg_file = temp_config_dir / "servers.json"
    assert not cfg_file.exists() or "my_plaintext" not in cfg_file.read_text(encoding="utf-8")


def test_save_servers_leaves_no_temp_files(temp_config_dir: Path):
    """Atomic writes clean up after themselves: no .tmp files remain in the config dir."""
    save_servers([Server(name="S", host="h", username="u", password="pw")])
    save_settings({"encryption_enabled": False})

    leftovers = list(temp_config_dir.glob("*.tmp"))
    assert leftovers == []


def test_upsert_server_new(temp_config_dir: Path):
    """Test inserting new server."""
    server = Server(name="NewServer", host="192.168.1.1", username="user")
    upsert_server(server)

    servers = load_servers()
    assert len(servers) == 1
    assert servers[0].name == "NewServer"


def test_upsert_server_update(servers_json_file: Path):
    """Test updating existing server."""
    servers = load_servers()
    server = servers[0]
    server.password = "new_password"

    upsert_server(server)

    loaded = load_servers()
    updated = next(s for s in loaded if s.id == server.id)
    assert updated.password == "new_password"


def test_remove_server_exists(servers_json_file: Path):
    """Test removing existing server."""
    servers = load_servers()
    server_id = servers[0].id

    result = remove_server(server_id)
    assert result is True

    remaining = load_servers()
    assert len(remaining) == 2
    assert all(s.id != server_id for s in remaining)


def test_remove_server_not_exists(servers_json_file: Path):
    """Test removing non-existent server."""
    result = remove_server("non-existent-id")
    assert result is False

    servers = load_servers()
    assert len(servers) == 3  # unchanged


def test_record_server_use_updates_metadata(servers_json_file: Path):
    """Test successful usage recording updates count and timestamp."""
    result = record_server_use("test-id-002")

    assert result is True

    servers = load_servers()
    updated = next(server for server in servers if server.id == "test-id-002")
    assert updated.use_count == 1
    assert updated.last_used_at is not None


def test_record_server_use_not_found(servers_json_file: Path):
    """Test usage recording returns False for unknown server IDs."""
    result = record_server_use("missing-id")

    assert result is False


def test_set_server_favorite_updates_server(servers_json_file: Path):
    """Test favorite flag can be updated for an existing server."""
    result = set_server_favorite("test-id-003", True)

    assert result is True

    servers = load_servers()
    updated = next(server for server in servers if server.id == "test-id-003")
    assert updated.favorite is True


def test_set_server_favorite_not_found(servers_json_file: Path):
    """Test favorite update returns False for unknown server IDs."""
    result = set_server_favorite("missing-id", True)

    assert result is False


def test_find_server_by_id(servers_json_file: Path):
    """Test finding server by exact ID."""
    servers = load_servers()
    target_id = servers[0].id

    found = find_server(target_id)
    assert found is not None
    assert found.id == target_id


def test_find_server_by_id_prefix(temp_config_dir: Path):
    """Test finding server by unique ID prefix."""
    save_servers(
        [
            Server(id="alpha-11111111", name="Alpha", host="host1", username="user1"),
            Server(id="beta-22222222", name="Beta", host="host2", username="user2"),
        ]
    )

    found = find_server("alpha-11")

    assert found is not None
    assert found.name == "Alpha"


def test_find_server_by_exact_name(servers_json_file: Path):
    """Test finding server by exact name (case-insensitive)."""
    found = find_server("TestServer1")
    assert found is not None
    assert found.name == "TestServer1"

    found_lower = find_server("testserver1")
    assert found_lower is not None
    assert found_lower.name == "TestServer1"


def test_find_server_by_partial_name(servers_json_file: Path):
    """Test finding server by partial name match."""
    found = find_server("Server1")
    assert found is not None
    assert found.name == "TestServer1"


def test_find_server_not_found(servers_json_file: Path):
    """Test finding non-existent server."""
    found = find_server("NonExistent")
    assert found is None


def test_find_server_multiple_partial_matches(servers_json_file: Path):
    """Test that partial match returns None if multiple servers match."""
    # "TestServer" matches both TestServer1 and TestServer2
    found = find_server("TestServer")
    assert found is None  # ambiguous


def test_find_server_unique_partial(servers_json_file: Path):
    """Test that unique partial match works."""
    found = find_server("Server3")  # unique partial - only TestServer3 matches
    assert found is not None
    assert found.name == "TestServer3"


def test_find_server_unique_match_by_username(servers_json_file: Path):
    """Test broad match: a unique username substring resolves to that server.

    Sample fixture: only TestServer1 has username 'admin' → should resolve.
    Before the broad-match unification this returned None (find_server only
    searched id/name), so `bssh connect admin` fell through to the picker
    while `bssh ls admin` showed the match.
    """
    found = find_server("admin")
    assert found is not None
    assert found.name == "TestServer1"


def test_find_server_unique_match_by_tag(servers_json_file: Path):
    """Test broad match: a unique tag substring resolves to that server.

    Sample fixture: only TestServer2 has tag 'dev' → should resolve.
    """
    found = find_server("dev")
    assert found is not None
    assert found.name == "TestServer2"


def test_find_server_unique_match_by_host(servers_json_file: Path):
    """Test broad match: a unique host substring resolves to that server."""
    # Only TestServer3 has 'example.com' as host
    found = find_server("example.com")
    assert found is not None
    assert found.name == "TestServer3"


def test_find_server_ambiguous_broad_match_returns_none(temp_config_dir: Path):
    """Test that a query matching multiple servers via any broad field returns None.

    Caller falls back to a picker over the ambiguous candidates. Here 'prod'
    matches one server by name and another by tag.
    """
    save_servers(
        [
            Server(id="a", name="production-db", host="p.example", username="u", tags=[]),
            Server(id="b", name="staging", host="s.example", username="u", tags=["prod-critical"]),
        ]
    )
    found = find_server("prod")
    assert found is None  # ambiguous across name and tag, picker path triggers
