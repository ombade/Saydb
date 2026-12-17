"""Ids that sort by the time they were made."""

import secrets
import time
from uuid import UUID


def new_id() -> str:
    """Return a UUID version 7. Python has its own from 3.14 on."""
    milliseconds = time.time_ns() // 1_000_000
    value = (milliseconds & (2**48 - 1)) << 80 | secrets.randbits(80)
    value = value & ~(0xF << 76) | 7 << 76  # version
    value = value & ~(0b11 << 62) | 0b10 << 62  # variant
    return str(UUID(int=value))
