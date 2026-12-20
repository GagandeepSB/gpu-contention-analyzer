"""Time three equal trace slices, including initial frame loading."""

import hashlib
import json
import sys
import time
from pathlib import Path

from gpucheck import frames


def main(root: Path) -> None:
    """Print CPU milliseconds and a checksum without exposing local data."""
    trial = json.loads((root / "trial.json").read_text())
    start = trial["start"]
    edges = [start + (trial["end"] - start) * i // 3 for i in range(4)]
    begin = time.process_time_ns()
    index = frames.read_frames(root) if hasattr(frames, "read_frames") else None
    loaded = time.process_time_ns()
    results = []
    for left, right in zip(edges, edges[1:]):
        if index is None:
            with (root / "frames.jsonl").open() as stream:
                result = frames.frames(
                    map(json.loads, stream), left, right, trial["hz"]
                )
        else:
            result = frames.measure(index, left, right, trial["hz"])
        results.append(result)
    end = time.process_time_ns()
    digest = hashlib.sha256(
        json.dumps(results, sort_keys=True).encode()
    ).hexdigest()
    print((end - begin) / 1e6, (end - loaded) / 1e6, digest)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
