"""Run explicitly on Windows. Uses two exact test targets and synthetic values only."""

import os
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from keyring.backends.Windows import WinVaultKeyring
from openai_image_mcp import key
from openai_image_mcp.windows_vault import SingleAccountVault


def main():
    service = f"openai-image-mcp-secure-round2-test-{uuid4().hex}"
    user = key.KEYRING_USERNAME
    targets = (service, f"{user}@{service}")
    legacy = WinVaultKeyring()
    legacy.persist = "local machine"
    assert all(legacy._read_credential(t) is None for t in targets), "Test target already present"

    with TemporaryDirectory() as root, patch.dict(os.environ, {"LOCALAPPDATA": root}), patch.object(
        key, "KEYRING_SERVICE", service
    ):
        store = key._store()
        assert isinstance(store, SingleAccountVault)
        try:
            key.save_api_key("fixture-first")
            assert key.stored_key() == "fixture-first"
            key.save_api_key("fixture-second")
            assert key.stored_key() == "fixture-second"
            assert legacy._read_credential(targets[1]) is None
            legacy.set_password(service, user, "fixture-legacy")
            assert legacy._read_credential(targets[1]).value == "fixture-second"
            key.save_api_key("fixture-migrated")
            assert legacy._read_credential(service).value == "fixture-migrated"
            assert legacy._read_credential(targets[1]) is None
            assert key.delete_api_key() and not key.delete_api_key()
        finally:
            for target in targets:
                if legacy._read_credential(target) is not None:
                    legacy._delete_password(target)
            assert all(legacy._read_credential(t) is None for t in targets)
    print("Windows Credential Manager passed: create, replace, legacy cleanup, delete; both targets absent.")


if __name__ == "__main__":
    main()
