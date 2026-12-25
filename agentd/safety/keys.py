"""API keys in the operating system's keychain (Windows Credential Manager, macOS Keychain).

A key entered in the app is checked with its provider, then stored in the
keychain under the service "agentd-keys", one entry per key name (for example
OPENAI_API_KEY). It is not written to the .env file, and an older copy of the
same key in .env is removed, so the key is never left in a plain text file.

At start-up every stored key is put into this process's environment, which is
how the model code reads keys. A key set in the environment or .env by hand
still works and wins, so developers and servers can keep using .env.

Set AGENTD_KEYCHAIN=0 to keep keys in .env instead (also used when no keychain
is available, for example on a Linux server without a keyring).
"""

import logging
import os
from pathlib import Path
from typing import Iterable, List, Optional

logger = logging.getLogger("agentd.keys")

SERVICE = "agentd-keys"


def keychain_enabled() -> bool:
    if os.getenv("AGENTD_KEYCHAIN", "1") in ("0", "false", "no"):
        return False
    try:
        import keyring  # noqa: F401
    except ImportError:
        return False
    return True


def key_names() -> List[str]:
    """Every key name a provider can use."""
    from agentd.models.config import PROVIDERS

    names = []
    for info in PROVIDERS.values():
        for name in (info.api_key_env, *info.extra_key_envs):
            if name and name not in names:
                names.append(name)
    return names


def store_key(name: str, value: str, env_path: Optional[Path] = None) -> str:
    """Store a key; returns "keychain" or "env-file". Always also sets it for this process."""
    os.environ[name] = value
    if keychain_enabled():
        try:
            import keyring

            keyring.set_password(SERVICE, name, value)
            if keyring.get_password(SERVICE, name) == value:
                _remove_from_env_file(name, env_path)
                return "keychain"
        except Exception as exc:  # no usable keychain: fall back to the file
            logger.warning(f"Could not use the keychain for {name}; saving it in .env instead: {type(exc).__name__}")
    from dotenv import set_key

    path = Path(env_path) if env_path else _env_file()
    path.touch(exist_ok=True)
    set_key(str(path), name, value, quote_mode="never")
    return "env-file"


def remove_key(name: str, env_path: Optional[Path] = None) -> None:
    """Forget a key everywhere agentd keeps it: this process, the keychain and .env."""
    os.environ.pop(name, None)
    _remove_from_env_file(name, env_path)
    if not keychain_enabled():
        return
    try:
        import keyring

        if keyring.get_password(SERVICE, name) is not None:
            keyring.delete_password(SERVICE, name)
    except Exception as exc:
        logger.warning(f"Could not remove {name} from the keychain: {type(exc).__name__}")


def load_keys(names: Optional[Iterable[str]] = None, blank_means_off: bool = False) -> List[str]:
    """Put keys from the keychain into the environment, unless already set there. Returns the names loaded.

    blank_means_off: a name that is set but empty stays empty, so TELEGRAM_BOT_TOKEN= switches a saved bot off."""
    if not keychain_enabled():
        return []
    loaded = []
    try:
        import keyring

        for name in names or key_names():
            if os.environ.get(name) or (blank_means_off and name in os.environ):
                continue
            value = keyring.get_password(SERVICE, name)
            if value:
                os.environ[name] = value
                loaded.append(name)
    except Exception as exc:
        logger.warning(f"Could not read keys from the keychain: {type(exc).__name__}")
    return loaded


# ---- longer secrets, such as the sign-ins of connected apps

APPS_SERVICE = "agentd-apps"
PIECE = 1000  # Windows keeps at most 2560 bytes in one entry, and tokens can be longer


def store_secret(name: str, text: str) -> bool:
    """Keep a text of any length in the keychain. False when there is no usable keychain."""
    if not keychain_enabled():
        return False
    pieces = [text[i:i + PIECE] for i in range(0, len(text), PIECE)] or [""]
    try:
        import keyring

        before = int((keyring.get_password(APPS_SERVICE, name) or "1").partition("\n")[0])
        for number, piece in enumerate(pieces[1:], 1):
            keyring.set_password(APPS_SERVICE, f"{name}#{number}", piece)
        keyring.set_password(APPS_SERVICE, name, f"{len(pieces)}\n{pieces[0]}")
        for number in range(len(pieces), before):
            keyring.delete_password(APPS_SERVICE, f"{name}#{number}")
        return load_secret(name) == text
    except Exception as exc:
        logger.warning(f"Could not use the keychain for {name}: {type(exc).__name__}")
        return False


def load_secret(name: str) -> Optional[str]:
    if not keychain_enabled():
        return None
    try:
        import keyring

        first = keyring.get_password(APPS_SERVICE, name)
        if first is None:
            return None
        count, _, text = first.partition("\n")
        return text + "".join(keyring.get_password(APPS_SERVICE, f"{name}#{n}") or "" for n in range(1, int(count)))
    except Exception as exc:
        logger.warning(f"Could not read {name} from the keychain: {type(exc).__name__}")
        return None


def delete_secret(name: str) -> None:
    if not keychain_enabled():
        return
    try:
        import keyring

        first = keyring.get_password(APPS_SERVICE, name)
        if first is not None:
            for number in range(1, int(first.partition("\n")[0])):
                keyring.delete_password(APPS_SERVICE, f"{name}#{number}")
            keyring.delete_password(APPS_SERVICE, name)
    except Exception as exc:
        logger.warning(f"Could not remove {name} from the keychain: {type(exc).__name__}")


def _env_file() -> Path:
    from agentd.models.settings import env_file_path

    return env_file_path()


def _remove_from_env_file(name: str, env_path: Optional[Path]) -> None:
    path = Path(env_path) if env_path else _env_file()
    if not path.is_file():
        return
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    kept = [line for line in lines if not line.lstrip().startswith((f"{name}=", f"export {name}="))]
    if len(kept) != len(lines):
        path.write_text("".join(kept), encoding="utf-8")
