"""Write strict JSON alongside raw evidence."""

import json


def save(path, data):
    """Replace a derived document only after serialization succeeds."""
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
    tmp.replace(path)
