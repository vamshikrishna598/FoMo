"""Replay dated books without live calls. One record per symbol and session."""

import json
import sys
from pathlib import Path

from hosted.priority import NAMES, evaluate


def replay(paths):
    seen = set()
    for path in paths:
        data = json.loads(Path(path).read_text())
        if data["date"] in seen:
            raise ValueError("Duplicate session")
        seen.add(data["date"])
        for symbol in NAMES:
            try:
                b = data["books"][symbol]
                if b["symbol"] != symbol or b["asof"] != data["date"]:
                    raise ValueError("Mixed session or ticker")
                yield evaluate(b)
            except (KeyError, ArithmeticError, ValueError, RuntimeError) as exc:
                yield dict(asof=data["date"], symbol=symbol, error=str(exc))


if __name__ == "__main__":
    for result in replay(sys.argv[1:]):
        print(json.dumps(result, allow_nan=False), flush=True)
