"""Build read-only assets from FoMo examples. Online quotes are requested separately at runtime."""

import json
import shutil
from pathlib import Path

from plotly.offline import get_plotlyjs

from derivpricing.pnl.demo import run_demo_case
from examples.surface_check import fit_surface

from .market_session import records

HERE = Path(__file__).resolve().parent
STATIC = HERE.parent / "src/fomo_ui/static"
CASES = (1, 2, 3, 4, 5, 6, 11, 12, 13, 18)


def build():
    out = HERE / "public"
    out.mkdir(exist_ok=True)
    for obsolete in ("session.html","instruments.html","market-check.html"):
        (out/obsolete).unlink(missing_ok=True)
    rows={row['kind']:row for row in records()}
    assets="const comparisons="+json.dumps(rows,allow_nan=False)+";\n"
    assets+="const tradeExamples="+(HERE/"trade_examples.json").read_text()+";\n"
    assets+="const vanillaHistory="+(HERE/"vanilla_history.json").read_text()+";\n"
    (out/'comparisons.js').write_text(assets+(HERE/'comparisons.js').read_text())
    shutil.copyfile(HERE/'comparisons.css',out/'comparisons.css')
    for name in ("desk.css", "common.js", "pnl.js", "risk.js"):
        shutil.copyfile(STATIC / name, out / name)
    shutil.copytree(STATIC / "fonts", out / "fonts", dirs_exist_ok=True)
    (out / "plotly.js").write_text(get_plotlyjs(), encoding="utf8")
    _, frame = fit_surface()
    (out / "surface.json").write_text(frame.to_json(orient="records"))
    cases = [run_demo_case(i) for i in CASES]
    (out / "cases.json").write_text(json.dumps(cases, allow_nan=False))
    html = (STATIC / "index.html").read_text(encoding="utf8").split('<main id="main"')[0]
    html = html.replace("Desk 6.11", "6.11 · Market").replace(
        "compare fair value with an independent mark", "explore the model assumptions"
    )
    html = html.replace(
        "Follow the pricing ticker or enter another symbol.",
        "Inspect the selected stock’s option chain."
    ).replace(
        "Try a synthetic move, upload positions for a scenario or "
        "reconcile signed daily marks and cash flows.",
        "Explain ten synthetic portfolio moves using opening Greeks, "
        "sequential repricing and Shapley attribution.",
    )
    html = html.replace(
        "Stock and option data come from Yahoo Finance", "Stock and option data come from DoltHub"
    )
    html = html.split('<section class="checks">')[0]
    (out / "index.html").write_text(
        html + (HERE / "demo.html").read_text(encoding="utf8"), encoding="utf8"
    )
    shutil.copyfile(HERE / "demo.js", out / "demo.js")
    shutil.copyfile(HERE / "market-check.html", out / "market-check.html")
    shutil.copyfile(HERE / "market_validation.js", out / "market_validation.js")



if __name__ == "__main__":
    build()
