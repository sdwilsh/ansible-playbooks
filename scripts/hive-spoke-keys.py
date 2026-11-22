#!/usr/bin/env python3
"""Derive the hub keys of one Hive spoke from the master secret of the hub.

A spoke that holds the master `HIVE_HUB_SECRET` can derive the keys of every
other spoke.  The hub derives the same values for a spoke it hosts, so give the
spoke those six values and not the master.

The master is the raw string, not decoded from hex.  Every value is lowercase
hex.

    per-hive key = HMAC-SHA256(key=master, message=INFO || 0x00 || hive ID)
    public key   = Ed25519 public key of the seed HMAC-SHA256(key=master, message=INFO)

    HIVE_CUSTOMER_MATCH_KEY  per-hive  hive-customer-match-v1
    HIVE_HEARTBEAT_KEY       per-hive  hive-heartbeat-v1
    HIVE_INVITE_KEY          per-hive  hive-invite-v1
    HIVE_SESSION_PUBLIC_KEY  public    hive-session-ed25519-v1
    HIVE_SSO_PUBLIC_KEY      public    hive-sso-ed25519-v1
    HIVE_TERMINAL_KEY        per-hive  hive-terminal-v1

The script reads the master from standard input and never from an argument.  It
vaults the four per-hive keys with `ansible-vault encrypt_string`, and prints
YAML for the `stringData` of the Secret.  With --plain, it prints NAME=value
lines and vaults nothing.
"""
import argparse
import hashlib
import hmac
import re
import subprocess
import sys

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

MIN_MASTER_LENGTH = 32

PER_HIVE = {
    "HIVE_CUSTOMER_MATCH_KEY": "hive-customer-match-v1",
    "HIVE_HEARTBEAT_KEY": "hive-heartbeat-v1",
    "HIVE_INVITE_KEY": "hive-invite-v1",
    "HIVE_TERMINAL_KEY": "hive-terminal-v1",
}
PUBLIC = {
    "HIVE_SESSION_PUBLIC_KEY": "hive-session-ed25519-v1",
    "HIVE_SSO_PUBLIC_KEY": "hive-sso-ed25519-v1",
}


def derive(master: bytes, hive_id: str) -> dict[str, str]:
    def mac(message: bytes) -> str:
        return hmac.new(master, message, hashlib.sha256).hexdigest()

    def public(seed_hex: str) -> str:
        key = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(seed_hex))
        return key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()

    values = {}
    for name, info in PER_HIVE.items():
        values[name] = mac(info.encode() + b"\x00" + hive_id.encode())
    for name, info in PUBLIC.items():
        values[name] = public(mac(info.encode()))
    return dict(sorted(values.items()))


def vault(name: str, value: str) -> str:
    result = subprocess.run(
        ["ansible-vault", "encrypt_string", "--stdin-name", name],
        input=value,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        sys.exit(f"ansible-vault failed for {name}: {result.stderr.strip()}")
    return result.stdout.rstrip("\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("hive_id", help="the HIVE_ID of the spoke")
    parser.add_argument("--plain", action="store_true", help="print NAME=value lines, vault nothing")
    args = parser.parse_args()

    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", args.hive_id) or args.hive_id.startswith("byo-"):
        sys.exit("the hive ID must be lowercase letters, digits and hyphens, and not start with byo-")
    if sys.stdin.isatty():
        sys.exit("pipe the master on standard input; it is never read from an argument")

    master = sys.stdin.buffer.read().removesuffix(b"\n")
    if len(master) < MIN_MASTER_LENGTH or master != master.strip():
        sys.exit(f"the master must be at least {MIN_MASTER_LENGTH} characters with no whitespace at the ends")

    values = derive(master, args.hive_id)
    if any(master.decode(errors="ignore") in value for value in values.values()):
        sys.exit("a derived value contains the master; refusing to print it")

    if args.plain:
        for name, value in values.items():
            print(f"{name}={value}")
        return
    for name, value in values.items():
        if name in PER_HIVE:
            print("      " + vault(name, value))
        else:
            print(f"      {name}: {value}")


if __name__ == "__main__":
    main()
