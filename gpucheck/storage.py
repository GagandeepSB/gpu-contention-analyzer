"""Write strict JSON alongside raw evidence."""

import json
from pathlib import Path


def save(path: Path, data: object) -> None:
    """Replace a derived document only after serialization succeeds."""
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
    tmp.replace(path)
