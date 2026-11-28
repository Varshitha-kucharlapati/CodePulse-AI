import os
from pathlib import Path


def secret(name: str, default: str = "") -> str:
    """Read an environment value or its mounted-file equivalent."""
    value = os.getenv(name)
    filename = os.getenv(name + "_FILE")
    if not filename:
        return value if value is not None else default
    if value is not None:
        raise ValueError(f"Set only one of {name} and {name}_FILE")
    try:
        value = Path(filename).read_text(encoding="utf-8").rstrip("\r\n")
    except (OSError, UnicodeError):
        raise ValueError(f"Cannot read {name}_FILE") from None
    if not value:
        raise ValueError(f"{name}_FILE is empty")
    return value
