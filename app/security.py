from dataclasses import dataclass
import hashlib
import hmac
import secrets


@dataclass(frozen=True)
class Principal:
    role: str
    subject: str


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    derived = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 310_000)
    return f"pbkdf2_sha256$310000${salt}${derived.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algorithm, rounds, salt, expected = stored.split("$")
        iterations = int(rounds)
        if algorithm != "pbkdf2_sha256" or not 1 <= iterations <= 2_000_000:
            return False
        for salt_bytes in (bytes.fromhex(salt), salt.encode()):
            actual = hashlib.pbkdf2_hmac("sha256", password.encode(), salt_bytes, iterations).hex()
            if hmac.compare_digest(expected, actual):
                return True
        return False
    except (ValueError, TypeError):
        return False


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
