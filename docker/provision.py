"""Create missing local stack secrets. Only --rotate-admin replaces an existing file.

Runs in the API image, which already has argon2 and openssl, so the host needs only
Docker. The plaintext admin password is prompted for and never written anywhere.
"""

import argparse
import secrets
import subprocess
import sys
from getpass import getpass
from pathlib import Path
from typing import Literal

from argon2 import PasswordHasher

MIN_PASSWORD_LENGTH = 12


def write_secret(path: Path, value: str, mode: Literal["x", "w"] = "x") -> None:
    with path.open(mode, encoding="utf-8", newline="\n") as file:
        file.write(value)
    path.chmod(0o600)


def read_password(from_stdin: bool) -> str:
    if from_stdin:
        password = sys.stdin.readline().rstrip("\r\n")
    else:
        password = getpass("New admin password: ")
        if password != getpass("Repeat admin password: "):
            raise SystemExit("Passwords do not match; nothing was written for the admin.")
    if len(password) < MIN_PASSWORD_LENGTH:
        raise SystemExit(f"Use at least {MIN_PASSWORD_LENGTH} characters.")
    return password


def create_certificate(certificate: Path, key: Path) -> None:
    # A leaf certificate (CA:FALSE): trusting it cannot vouch for any other site.
    subprocess.run(
        [
            "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-sha256",
            "-days", "365",
            "-subj", "/CN=InferLab local development",
            "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1",
            "-addext", "basicConstraints=critical,CA:FALSE",
            "-addext", "extendedKeyUsage=serverAuth",
            "-keyout", str(key),
            "-out", str(certificate),
        ],
        check=True,
        stderr=subprocess.DEVNULL,
    )  # fmt: skip
    key.chmod(0o600)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=Path("/provision"))
    parser.add_argument("--admin-password-stdin", action="store_true")
    parser.add_argument(
        "--rotate-admin",
        action="store_true",
        help="replace the admin password; restart the API after",
    )
    args = parser.parse_args()

    secret_dir, tls_dir = args.directory / "secrets", args.directory / "tls"
    for directory in (secret_dir, tls_dir, args.directory / "worker"):
        directory.mkdir(parents=True, exist_ok=True)

    database, admin = secret_dir / "db-password", secret_dir / "admin-password-hash"
    certificate, key = tls_dir / "cert.pem", tls_dir / "key.pem"
    for path in (database, admin, certificate, key):
        # Docker Desktop creates an empty directory for a missing mounted file when
        # the stack is started before setup. rmdir refuses anything with content.
        if path.is_dir():
            path.rmdir()

    if database.exists():
        print("kept     database password")
    else:
        write_secret(database, secrets.token_hex(32))  # Hex needs no URL escaping.
        print("created  database password")

    if certificate.exists() != key.exists():
        raise SystemExit("Only one of cert.pem/key.pem exists; remove it and rerun setup.")
    if certificate.exists():
        print("kept     TLS certificate")
    else:
        create_certificate(certificate, key)
        print("created  TLS certificate for localhost and 127.0.0.1 (365 days)")

    if admin.exists() and not args.rotate_admin:
        print("kept     admin password hash")
    else:
        digest = PasswordHasher().hash(read_password(args.admin_password_stdin))
        # Rewritten in place: a running API container holds a mount on this file, so
        # deleting and recreating it fails on Docker Desktop.
        write_secret(admin, digest, "w")
        print("wrote    admin password hash")


if __name__ == "__main__":
    main()
