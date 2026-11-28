"""Print a new VAPID signing key for phone alerts (D-1054, RFC 8292).

    uv run python -m scripts.generate_vapid_key

Prints the private key in the form `vapid_private_key` takes (the P-256 scalar, base64url, 43
characters) and the public key browsers will be given, so an operator can check what the
console later serves. Paste the private key into the platform's credentials
(admin console, Platform configuration, Credentials, `vapid_private_key`), never into a file
in this repository. Nothing is written anywhere.
"""

from __future__ import annotations

from apps.api.notifications.push import b64url
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat


def main() -> None:
    key = ec.generate_private_key(ec.SECP256R1())
    scalar = key.private_numbers().private_value.to_bytes(32, "big")
    point = key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    print(f"vapid_private_key: {b64url(scalar)}")
    print(f"public key (served to browsers): {b64url(point)}")


if __name__ == "__main__":
    main()
