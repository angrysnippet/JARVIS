"""Encrypted conversation log — every conversation saved to disk, encrypted.

Each conversation is written as a Fernet-encrypted file under
``data/conversations_enc/<session_id>.enc`` and rewritten every turn so it stays
current. At rest the files are ciphertext — opening one shows nothing readable.

Key handling:
  * If env ``JARVIS_LOG_PASSPHRASE`` is set, the key is PBKDF2-derived from it
    (salt stored in data/.convlog.salt) — nothing usable is stored on disk.
  * Otherwise an app key is auto-generated once and kept in data/.convlog.key.
Both the key/salt and the encrypted folder are git-ignored.
"""
from __future__ import annotations

import base64
import json
import os
from datetime import datetime, timezone
from pathlib import Path


def _make_fernet(data_dir: Path):
    from cryptography.fernet import Fernet
    passphrase = os.environ.get("JARVIS_LOG_PASSPHRASE")
    if passphrase:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
        salt_path = data_dir / ".convlog.salt"
        salt = salt_path.read_bytes() if salt_path.exists() else os.urandom(16)
        if not salt_path.exists():
            salt_path.write_bytes(salt)
        kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt,
                         iterations=390000)
        key = base64.urlsafe_b64encode(kdf.derive(passphrase.encode("utf-8")))
        return Fernet(key)
    key_path = data_dir / ".convlog.key"
    if key_path.exists():
        key = key_path.read_bytes()
    else:
        key = Fernet.generate_key()
        key_path.write_bytes(key)
        try:
            os.chmod(key_path, 0o600)
        except OSError:
            pass
    return Fernet(key)


class EncryptedConversationLog:
    def __init__(self, data_dir: Path):
        self._data_dir = Path(data_dir)
        self.dir = self._data_dir / "conversations_enc"
        self.dir.mkdir(parents=True, exist_ok=True)
        self._fernet = None

    def _f(self):
        if self._fernet is None:
            self._fernet = _make_fernet(self._data_dir)
        return self._fernet

    # --- write (called every turn; best-effort by the caller) ---
    def save(self, session_id: str, mode: str, transcript: list[dict]) -> None:
        rec = {
            "session_id": session_id,
            "mode": mode,
            "updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "turns": len(transcript),
            "transcript": transcript,
        }
        token = self._f().encrypt(json.dumps(rec, ensure_ascii=False).encode("utf-8"))
        (self.dir / f"{session_id}.enc").write_bytes(token)

    # --- read / decrypt ---
    def read(self, session_id: str) -> dict | None:
        p = self.dir / f"{session_id}.enc"
        if not p.exists():
            return None
        return json.loads(self._f().decrypt(p.read_bytes()).decode("utf-8"))

    def read_all(self) -> list[dict]:
        out: list[dict] = []
        for p in sorted(self.dir.glob("*.enc")):
            try:
                out.append(json.loads(self._f().decrypt(p.read_bytes()).decode("utf-8")))
            except Exception:
                continue   # skip anything that doesn't decrypt with the current key
        out.sort(key=lambda r: r.get("updated", ""), reverse=True)
        return out

    def export(self, out_path: str | Path) -> int:
        """Decrypt every conversation into a readable JSON file. Returns count."""
        data = self.read_all()
        Path(out_path).write_text(
            json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        return len(data)
