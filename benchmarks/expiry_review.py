"""Run both calibrations on pinned data. No live calls or API tokens."""

import json
import sys
from pathlib import Path

from hosted.expiry_review import review

if __name__ == "__main__":
    for path in sys.argv[1:] or ["hosted/snapshot.json"]:
        for symbol, book in json.loads(Path(path).read_text())["books"].items():
            print(
                json.dumps(
                    dict(symbol=symbol, asof=book["asof"], **review(book, baseline=True)),
                    allow_nan=False,
                ),
                flush=True,
            )
