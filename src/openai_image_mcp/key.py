"""Stores, loads, checks, and removes the OpenAI API key.

The key lives in the operating system's credential store (Windows Credential
Manager, macOS Keychain, or the Secret Service on Linux), never in a file.
"""

import os
from contextlib import contextmanager
from dataclasses import dataclass, field

import keyring
import keyring.errors
import openai

KEYRING_SERVICE = "openai-image-mcp-secure"
KEYRING_USERNAME = "api-key"

SETUP_HINT = "run `uv run manage.py key` in the openai-image-mcp-secure folder"

# The only place the key is ever sent. Fixed here rather than read from
# OPENAI_BASE_URL, so a changed environment can't redirect the key elsewhere.
OPENAI_API_URL = "https://api.openai.com/v1"


def make_client(api_key: str, timeout: float = 30, source: str | None = None,
                key_source: str | None = None) -> openai.OpenAI:
    from . import ledger
    import httpx2

    if os.environ.get("OPENAI_CUSTOM_HEADERS"):
        raise MissingKeyError("Remove OPENAI_CUSTOM_HEADERS before starting the private server.")

    def sending(request):
        if request.url.scheme != "https" or request.url.host != "api.openai.com" or request.url.port not in (None, 443):
            raise RuntimeError("Destination rejected by private server.")
        if request.method == "GET":
            request.extensions["audit_id"] = ledger.start_lookup(source, key_source)

    def received(response):
        if audit_id := response.request.extensions.get("audit_id"):
            ledger.end_lookup(audit_id, response.status_code)

    transport = httpx2.Client(trust_env=False, follow_redirects=False, timeout=timeout,
                              event_hooks={"request": [sending], "response": [received]})
    client = openai.OpenAI(api_key=api_key, base_url=OPENAI_API_URL, timeout=timeout,
                         max_retries=0, http_client=transport)
    client.image_mcp_key_source = key_source
    return client


class MissingKeyError(RuntimeError):
    """No usable API credential is available."""


class CredentialStoreError(MissingKeyError):
    """The credential store could not complete a verified operation."""


@dataclass(frozen=True)
class ResolvedKey:
    value: str = field(repr=False)
    source: str


def resolve_api_key() -> ResolvedKey:
    saved = stored_key()
    if saved:
        return ResolvedKey(saved, "credential_store")
    if os.environ.get("OPENAI_IMAGE_MCP_ALLOW_ENV_API_KEY") == "1":
        env_key = os.environ.get("OPENAI_API_KEY")
        if env_key:
            return ResolvedKey(env_key, "environment")
    raise MissingKeyError(f"No OpenAI API key is stored. To add one, {SETUP_HINT}.")


def load_api_key() -> str:
    return resolve_api_key().value


def _store():
    if os.name == "nt":
        if os.environ.get("PYTHON_KEYRING_BACKEND") == "keyring.backends.fail.Keyring":
            from keyring.backends.fail import Keyring
            return Keyring()
        from .windows_vault import SingleAccountVault
        store = SingleAccountVault()
        store.persist = "local machine"
        return store
    return keyring.get_keyring()


@contextmanager
def _credential_access(*, write=False):
    from .ledger import connection_slot
    from .policy import data_dir

    root = data_dir()
    try:
        if write or (root / "credentials.lock").exists():
            root.mkdir(parents=True, exist_ok=True)
            with connection_slot(root, "credentials.lock"):
                yield _store()
        else:
            yield _store()
    except CredentialStoreError:
        raise
    except Exception:
        raise CredentialStoreError(f"Credential store unavailable. Restore access, then {SETUP_HINT}.") from None


def stored_key() -> str | None:
    from .policy import data_dir

    lock = data_dir() / "credentials.lock"
    if not lock.exists():
        with _credential_access() as store:
            value = store.get_password(KEYRING_SERVICE, KEYRING_USERNAME)
        if not lock.exists():
            return value
    # A first writer may have created the lock during the initial lookup.
    with _credential_access() as store:
        return store.get_password(KEYRING_SERVICE, KEYRING_USERNAME)


def _remove_all(store, service):
    removed = False
    # Older WinVault installations may also have a username@service entry.
    for _ in range(2):
        if store.get_password(service, KEYRING_USERNAME) is None:
            return removed
        store.delete_password(service, KEYRING_USERNAME)
        removed = True
    if store.get_password(service, KEYRING_USERNAME) is not None:
        raise CredentialStoreError("Credential deletion could not be verified.")
    return removed


def delete_api_key() -> bool:
    with _credential_access(write=True) as store:
        return _remove_all(store, KEYRING_SERVICE)


def save_api_key(key: str) -> None:
    """Replace in place, read back, then clear any historical compound entry."""
    service, user = KEYRING_SERVICE, KEYRING_USERNAME
    alias = f"{user}@{service}"
    with _credential_access(write=True) as store:
        old = store.get_password(service, user)
        try:
            store.set_password(service, user, key)
            if store.get_password(service, user) != key:
                raise CredentialStoreError("Credential verification failed.")
            _remove_all(store, alias)
            if store.get_password(service, user) != key:
                raise CredentialStoreError("Primary credential verification failed.")
        except Exception:
            try:
                if old is None:
                    _remove_all(store, service)
                else:
                    try:
                        restore = store.get_password(service, user) != old or store.get_password(alias, user) is not None
                    except Exception:
                        restore = True
                    if restore:
                        store.set_password(service, user, old)
                    _remove_all(store, alias)
                    if store.get_password(service, user) != old:
                        raise CredentialStoreError("Restoration could not be verified.")
            except Exception:
                raise CredentialStoreError("Credential replacement failed and recovery could not be verified. Check the credential store before continuing.") from None
            raise CredentialStoreError("Credential replacement failed. Previous state verified.") from None


def key_problem(key: str) -> str | None:
    """Catches pastes that can't be a key, before bothering OpenAI.

    OpenAI doesn't document a key format, so this deliberately doesn't require
    the usual "sk-" prefix: whether a key is valid is OpenAI's call, made by
    check_api_key. Today's keys start with "sk-" and run about 160 characters.
    """
    if not key:
        return (
            "Nothing was pasted. In the older Windows PowerShell window, Ctrl+V may not paste into "
            "a hidden prompt; right-click to paste instead."
        )
    if any(c.isspace() for c in key):
        return "The pasted text contains spaces or line breaks, so it can't be a single key."
    return None


def paste_summary(key: str) -> str:
    """Describes what was pasted without revealing it."""
    prefix_note = "starts with sk-" if key.startswith("sk-") else "doesn't start with sk-, as OpenAI keys usually do"
    return f"Received {len(key)} characters; it {prefix_note}."


def describe_key(key: str) -> str:
    """A safe way to refer to a key: its length, plus its last four characters when that
    reveals only a small part of it."""
    if len(key) < 20:
        return f"a {len(key)}-character value"
    return f"a {len(key)}-character key ending in ...{key[-4:]}"


@dataclass(frozen=True)
class KeyCheck:
    ok: bool
    """Ready for image requests."""
    message: str
    key_valid: bool = False
    """OpenAI confirmed the key itself is genuine, even if it can't use the model yet.
    Defaults to False so a result that forgets to set it never gets a key saved."""


def check_api_key(key: str, model: str, *, key_source: str = "interactive") -> KeyCheck:
    """Asks OpenAI whether the key works and can see the image model. Costs nothing."""
    client = make_client(key, key_source=key_source)
    try:
        client.models.retrieve(model)
    except openai.AuthenticationError:
        return KeyCheck(False, "OpenAI rejected this key. It may be mistyped, revoked, or expired.", False)
    except openai.NotFoundError:
        return KeyCheck(
            False,
            f"The key works, but it can't use {model}. Complete Organization Verification on the "
            "OpenAI platform, or check that the key's project has access to image models.",
            True,
        )
    except openai.PermissionDeniedError:
        return KeyCheck(
            True,
            "OpenAI accepted the key, but it isn't allowed to read model details (a restricted key). "
            "Image requests may still work; if they don't, give the key access to images.",
            True,
        )
    except openai.APIConnectionError:
        return KeyCheck(False, "Couldn't reach OpenAI. Check your internet connection and try again.", False)
    except openai.APIError as err:
        return KeyCheck(False, f"OpenAI returned an unexpected error ({type(err).__name__}).", False)
    return KeyCheck(True, f"OpenAI accepted the key, and it can use {model}.", True)
