"""Comptes, mots de passe et rôles."""
from __future__ import annotations

import hashlib
import hmac
import os

ROLES = {"demarcheur": "Démarcheur", "charge": "Chargé de contrat", "bureau": "Bureau"}


def hash_password(pw: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, 240_000)
    return f"pbkdf2${salt.hex()}${dk.hex()}"


def check_password(pw: str, stored: str) -> bool:
    try:
        _, salt, dk = stored.split("$")
    except ValueError:
        return False
    test = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 240_000)
    return hmac.compare_digest(test.hex(), dk)
