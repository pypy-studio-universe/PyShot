"""Small secrets (Google sign-in) in the macOS login Keychain, never in PyShot's settings file."""
from __future__ import annotations

SERVICE = "PyShot Google Drive"
NOT_FOUND = -25300


class KeychainError(Exception):
    for_user = True                  # the message is written for people


def _security():
    try:
        import Security  # type: ignore  (pyobjc-framework-Security)
    except ImportError as exc:
        raise KeychainError("PyShot needs one more package to use the Keychain. In the PyShot folder, run: "
                            ".venv/bin/pip install -r requirements.txt") from exc
    return Security


def _query(sec, account: str) -> dict:
    return {sec.kSecClass: sec.kSecClassGenericPassword, sec.kSecAttrService: SERVICE,
            sec.kSecAttrAccount: account}


def save(account: str, secret: str) -> None:
    sec = _security()
    delete(account)
    item = {**_query(sec, account), sec.kSecValueData: secret.encode()}
    status, _ = sec.SecItemAdd(item, None)
    if status:
        raise KeychainError(f"The Keychain did not accept the Google sign-in (error {status}).")


def load(account: str) -> str:
    """The stored secret, or '' if there is none."""
    sec = _security()
    query = {**_query(sec, account), sec.kSecReturnData: True, sec.kSecMatchLimit: sec.kSecMatchLimitOne}
    status, data = sec.SecItemCopyMatching(query, None)
    if status == NOT_FOUND:
        return ""
    if status:
        raise KeychainError(f"PyShot could not read its Google sign-in from the Keychain (error {status}).")
    return bytes(data).decode()


def delete(account: str) -> None:
    sec = _security()
    status = sec.SecItemDelete(_query(sec, account))
    if status not in (0, NOT_FOUND):
        raise KeychainError(f"The Keychain could not remove the Google sign-in (error {status}).")
