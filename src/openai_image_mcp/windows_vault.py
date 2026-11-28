"""Single-account writes on the pinned Windows keyring backend."""

from keyring.backends.Windows import WinVaultKeyring
from keyring.errors import KeyringError


class SingleAccountVault(WinVaultKeyring):
    def set_password(self, service, username, password):
        # WinVault's multi-account set_password copies the previous password to
        # username@service. CredWrite on this dedicated target replaces it atomically.
        existing = self._read_credential(service)
        if existing is not None and existing["UserName"] != username:
            raise KeyringError("Credential target belongs to a different account.")
        self._set_password(service, username, password)
