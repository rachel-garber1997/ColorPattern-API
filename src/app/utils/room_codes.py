from __future__ import annotations

import secrets

# Excludes visually ambiguous characters (0/O, 1/I/L) since people type
# these in by hand to join a room.
ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 6


def generate_room_code() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))
