"""Generate the documentation figures offline. Run from the project root with dev extras."""

from math import exp
from pathlib import Path

import matplotlib
import numpy as np
import pandas as pd

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from derivpricing.instruments.equity import (
    AmericanOption,
    AsianOption,
    Autocallable,
    BarrierOption,
    BasketOption,
    ConvertibleBond,
    DigitalOption,
    EuropeanOption,
    LookbackOption,
    VarianceSwap,
)
from derivpricing.marketdata.resolution import create_demo_snapshot
from derivpricing.pnl.demo import run_demo_case
from fomo_ui.close import daily_close

root = Path(__file__).resolve().parents[1]
dest = root / "docs/images/plots"
dest.mkdir(exist_ok=True)
navy = "#10253b"
teal = "#48e2bc"
gold = "#ffbf6b"
blue = "#89cfff"
ink = "#e4eff9"
plt.rcParams.update(
    {
        "figure.facecolor": navy,
        "axes.facecolor": navy,
        "text.color": ink,
        "axes.labelcolor": ink,
        "xtick.color": ink,
        "ytick.color": ink,
        "font.size": 11,
        "axes.titlesize": 14,
        "axes.titleweight": "bold",
        "axes.titlepad": 13,
        "legend.frameon": False,
        "legend.fontsize": 10,
        "lines.linewidth": 2.6,
        "axes.labelpad": 7,
    }
)


def panels(n=1):
    fig, ax = plt.subplots(1, n, figsize=(10, 3.25 if n == 1 else 3.65), layout="constrained")
    fig.set_constrained_layout_pads(w_pad=0.23, h_pad=0.18, wspace=0.07)
    for a in fig.axes:
        a.spines[:].set_visible(False)
        a.grid(axis="y", color="#30465c", linewidth=0.65)
        a.tick_params(length=0, pad=6)
        a.set_axisbelow(True)
    return fig, ax


def save(f, name):
    f.savefig(dest / (name + ".png"), dpi=150)
    plt.close(f)


def labels(a, title, x, y):
    a.set_title(title, loc="left")
    a.set(xlabel=x, ylabel=y)


def line(name, title, x, y, X, Y, ref=None):
    f, a = panels()
    labels(a, title, X, Y)
    a.plot(x, y, color=teal, marker="o" if len(x) < 16 else None)
    if ref is not None:
        a.axhline(ref, color=gold, ls="--", lw=1.5)
    save(f, name)


def bars(name, title, names, values, y):
    f, a = panels()
    labels(a, title, "", y)
    rects = a.bar(names, values, width=0.52, color=[teal if v >= 0 else gold for v in values])
    a.bar_label(rects, fmt="%.2f", padding=5, color=ink)
    a.margins(y=0.23)
    a.axhline(0, lw=0.8, color=blue)
    save(f, name)


def vanilla():
    c = EuropeanOption(265, 30, "call")
    s, r, v = 264.38, 0.0431, 0.30
    pv = c.price_bsm(s, r, v)
    print(
        "call",
        pv,
        "parity error",
        pv - EuropeanOption(265, 30, "put").price_bsm(s, r, v) - s + 265 * exp(-r * 30 / 365),
    )
    f, (a, b) = panels(2)
    x = np.linspace(210, 320, 111)
    labels(a, "Call value and payoff", "Underlying price (USD)", "USD per share")
    a.plot(x, [c.price_bsm(t, r, v) for t in x], color=teal, label="30 days left")
    a.plot(x, np.maximum(x - 265, 0), color=gold, ls="--", label="At expiry")
    a.scatter([s], [pv], s=40, color=ink, zorder=3)
    a.annotate(f"${pv:.2f}", (s, pv), xytext=(-43, 12), textcoords="offset points")
    a.legend(loc="upper left")
    n = [50, 100, 200, 400, 800]
    tree = [abs(pv - c.price_binomial(s, r, v, steps=i)) for i in n]
    pde = [abs(pv - c.price_pde(s, r, v, space_steps=2 * i, time_steps=i)) for i in n]
    print("tree", tree, "pde", pde)
    labels(b, "Error vs. Black–Scholes", "Steps", "Absolute error (USD)")
    b.semilogy(range(5), tree, "o-", color=teal, label="Binomial")
    b.semilogy(range(5), pde, "o--", color=gold, label="PDE")
    b.set_xticks(range(5), n)
    b.set_ylim(top=0.3)
    b.legend(ncol=2, loc="upper center")
    save(f, "european")
    put = AmericanOption(100, 365, "put")
    euro = EuropeanOption(100, 365, "put")
    x = np.linspace(65, 130, 50)
    y = [
        put.price_binomial(t, 0.03, 0.25, steps=600, q=0.01)
        - euro.price_binomial(t, 0.03, 0.25, steps=600, q=0.01)
        for t in x
    ]
    line(
        "american",
        "Early exercise premium  ·  600-step put trees",
        x,
        y,
        "Spot (USD)",
        "American − European (USD)",
    )
    print(
        "american",
        put.price_binomial(100, 0.03, 0.25, steps=4000, q=0.01),
        euro.price_binomial(100, 0.03, 0.25, steps=4000, q=0.01),
        put.price_pde(100, 0.03, 0.25, q=0.01),
    )
    d = DigitalOption(100, 90, "call", "cash", 1.0)
    x = np.linspace(60, 140, 161)
    f, a = panels()
    labels(a, "One dollar above the strike", "Underlying price (USD)", "USD")
    a.plot(x, [d.price_bsm(t, 0.04, 0.25) for t in x], color=teal, label="90 days left")
    a.step(x, (x > 100).astype(float), where="pre", color=gold, ls="--", label="At expiry")
    a.legend()
    save(f, "digital")
    print(
        "digital",
        d.price_bsm(100, 0.04, 0.25),
        DigitalOption(100, 90, "put", "cash", 1.0).price_bsm(100, 0.04, 0.25),
        exp(-0.04 * 90 / 365),
    )


def paths():
    a = AsianOption(100, 90, "call", fixing_days=(30, 60, 90))
    n = [1000, 5000, 10000, 50000, 100000]
    f, ax = panels()
    labels(ax, "Sampling error with three monthly fixings", "Paths", "Standard error (USD)")
    for ctrl, col in [(False, gold), (True, teal)]:
        results = [a.price_mc(100, 0.04, 0.25, paths=i, control=ctrl, seed=42) for i in n]
        print("asian", ctrl, results[-1])
        ax.loglog(
            n,
            [t.standard_error for t in results],
            color=col,
            marker="o",
            label="Geometric control" if ctrl else "Plain simulation",
        )
    ax.legend()
    save(f, "asian")
    vanilla = EuropeanOption(100, 90, "call")
    out = BarrierOption(100, 90, "call", 90, "down_out")
    inside = BarrierOption(100, 90, "call", 90, "down_in")
    print(
        "barrier",
        *[t.price_analytic(100, 0.04, 0.25) for t in (out, inside)],
        vanilla.price_bsm(100, 0.04, 0.25),
    )
    x = np.linspace(80, 125, 91)
    f, ax = panels()
    labels(ax, "Down barrier at 90  ·  strike 100", "Spot (USD)", "Call value (USD)")
    for trade, col, name in [(out, teal, "Knock-out"), (inside, gold, "Knock-in")]:
        ax.plot(x, [trade.price_analytic(s, 0.04, 0.25) for s in x], color=col, label=name)
    ax.plot(x, [vanilla.price_bsm(s, 0.04, 0.25) for s in x], color=blue, ls="--", label="Vanilla")
    ax.axvline(90, color=ink, ls=":", lw=1)
    ax.legend()
    save(f, "barrier")
    lookback = LookbackOption(100, 90, "call")
    print(
        "lookback",
        lookback.price_analytic(100, 0.04, 0.25),
        lookback.price_mc(100, 0.04, 0.25, seed=42, bridge=True),
        lookback.price_mc(100, 0.04, 0.25, seed=42, bridge=False),
    )
    x = np.linspace(100, 125, 51)
    line(
        "lookback",
        "Value locked in by a prior high  ·  spot held at 100",
        x,
        [
            LookbackOption(100, 90, "call", historical_extreme=s).price_analytic(100, 0.04, 0.25)
            for s in x
        ],
        "Running maximum (USD)",
        "Call value (USD)",
    )
    basket = BasketOption(100, 90, "call", (0.5, 0.5))
    x = np.arange(-0.9, 0.91, 0.1)

    def calc(rho, control=True):
        return basket.price_mc(
            [100, 100], 0.04, [0.2, 0.3], [[1, rho], [rho, 1]], seed=42, control=control
        )

    print("basket", calc(0.5), calc(0.5, False), calc(-0.5))
    line(
        "basket",
        "Two equally weighted stocks  ·  20% and 30% volatility",
        x,
        [calc(t).price for t in x],
        "Return correlation",
        "Basket call (USD)",
    )
    note = Autocallable((100, 100), (90, 180, 270, 365), 0.02)
    res = note.price_mc([100, 100], 0.04, [0.2, 0.3], [[1, 0.5], [0.5, 1]], seed=42)
    print("autocallable", res)
    bars(
        "autocallable",
        "When does the note redeem?",
        ["90 days", "180 days", "270 days", "Maturity"],
        100 * np.array([*res.call_probabilities, res.maturity_probability]),
        "Probability (%)",
    )
    bond = ConvertibleBond(1000, 730, 0.03, 10)
    x = np.arange(0, 501, 50)
    print("convertible", *[bond.price(95, 0.04, 0.25, 0.015, steps=n) for n in (500, 1000, 2000)])
    line(
        "convertible_bond",
        "Credit sensitivity  ·  two-year convertible",
        x,
        [bond.price(95, 0.04, 0.25, spread=t / 10000) for t in x],
        "Credit spread (bp)",
        "Bond value (USD)",
    )
    swap = VarianceSwap(0.25, 365, 252, notional=100)
    x = np.arange(10, 41)
    print("variance", swap.price(0.09, 0.04), swap.price(0.25**2, 0.04), swap.payoff(0.09))
    line(
        "variance_swap",
        "Long variance  ·  25% strike",
        x,
        [swap.payoff((t / 100) ** 2) for t in x],
        "Annualized realized volatility (%)",
        "Expiry payoff (USD)",
        0,
    )


def surface():
    m = create_demo_snapshot("DEMO")
    print("iv", m.get_iv(100, 90, model="svi"))
    from surface_check import fit_surface

    e, observed = fit_surface()
    q = e.svi_quotes
    p = e.svi_params.sort_values("days")
    print(e.svi_surface_checks())
    print("forward", m.get_forward(90), m.get_discount_factor(90), m.get_dividend_yield(90))
    k = np.linspace(
        q.groupby("days").log_moneyness.min().max(),
        q.groupby("days").log_moneyness.max().min(),
        101,
    )
    t = np.arange(30, 181, 3)
    w = np.array(
        [
            row.a + row.b * (row.rho * (k - row.m) + np.hypot(k - row.m, row.sigma))
            for row in p.itertuples()
        ]
    )
    z = np.sqrt(np.array([np.interp(t, p.days, col) for col in w.T]).T * 365 / t[:, None]) * 100
    f, (a, b) = panels(2)
    labels(a, "SVI surface", "log(K/F)", "Days to expiry")
    im = a.pcolormesh(k, t, z, cmap="viridis", shading="nearest")
    a.grid(False)
    a.set_yticks([30, 60, 90, 120, 150, 180])
    a.axhline(90, lw=1.2, ls="--", color="white")
    bar = f.colorbar(im, ax=a, pad=0.02, aspect=30)
    bar.ax.tick_params(labelsize=9)
    bar.set_label("IV (%)")
    labels(b, "90-day smile", "log(K/F)", "Implied volatility (%)")
    b.plot(k, z[20], color=teal, label="SVI")
    quote = q[q.days == 90]
    b.scatter(
        quote.log_moneyness,
        quote.iv_mid * 100,
        color=gold,
        s=37,
        zorder=4,
        label="Fit sample",
    )
    hold = observed[(observed.days == 90) & observed.held_out]
    b.scatter(
        hold.log_moneyness,
        hold.iv_mid * 100,
        facecolors="none",
        edgecolors=ink,
        s=45,
        label="Held out",
        zorder=4,
    )
    b.legend(loc="upper right", fontsize=9)
    print("quotes", quote[["log_moneyness", "iv_mid"]])
    err = np.array(
        [100 * (e.get_svi_iv(row.days, row.strike) - row.iv_mid) for row in q.itertuples()]
    )
    print("error", len(err), np.mean(err**2) ** 0.5, np.max(abs(err)))
    print("holdout RMSE", np.mean(observed[observed.held_out].error_pts ** 2) ** 0.5)
    save(f, "surface")
    days = [30, 60, 90, 120, 150, 180]
    line(
        "carry",
        "Forward price  ·  synthetic spot 100",
        days,
        [m.get_forward(d) for d in days],
        "Days",
        "Forward (USD)",
    )
    return m


def desk():
    r = run_demo_case(3)
    bars(
        "pnl",
        "One call  ·  same market move",
        ["Opening Greeks", "Sequential", "Shapley"],
        [r["greek"]["estimate"], r["sequential"]["change"], r["shapley"]["estimate"]],
        "Explained P&L (USD)",
    )
    c = daily_close((root / "examples/daily_close.csv").read_text())
    bars(
        "close",
        "Offsetting differences in the daily close",
        [row["trade_id"] for row in c["rows"]],
        [float(row["residual"]) for row in c["rows"]],
        "Residual (USD)",
    )
    d = pd.read_csv(root / "benchmarks/performance_comparison.csv").iloc[:2]
    f, a = panels()
    labels(a, "IV inversion  ·  recorded timings", "", "Time (ms)")
    for n, (key, color) in enumerate([("original_ms", gold), ("optimized_ms", teal)]):
        rect = a.bar(
            np.arange(2) + 0.34 * (n - 0.5),
            d[key],
            0.34,
            label=["Original", "Batched"][n],
            color=color,
        )
        a.bar_label(rect, fmt="%.2f", padding=4)
    a.legend()
    a.set_xticks([0, 1], d.input_size)
    a.margins(y=0.20)
    save(f, "timing")
    call = EuropeanOption(100, 30, "call")
    s = np.arange(90, 111, dtype=float)

    def value(x):
        return 100 * call.price_bsm(x, 0.04, 0.25, q=0.01)

    opening = value(100)
    delta = 100 * call.greeks(100, 0.04, 0.25, q=0.01)["delta"]
    print("risk", value(95) - opening, delta * (-5), value(105) - opening)
    f, a = panels()
    labels(a, "Frozen IV  ·  one 100-share call", "Spot change (USD)", "Position P&L (USD)")
    a.plot(s - 100, [value(x) - opening for x in s], color=teal, label="Full repricing")
    a.plot(s - 100, delta * (s - 100), color=gold, ls="--", label="Opening delta")
    a.legend()
    save(f, "risk")


if __name__ == "__main__":
    surface()
    desk()
    vanilla()
    paths()
