"""Regenerate the root figure from a deterministic snapshot."""

from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

from derivpricing.instruments.equity import EuropeanOption
from derivpricing.marketdata.resolution import create_demo_snapshot

market = create_demo_snapshot("DEMO")
call = EuropeanOption(100, 90, "call")
rate = market.get_rate(90)
iv = market.get_iv(100, 90)
premium = call.price_bsm(100, rate, iv)
fig, axes = plt.subplots(1, 3, figsize=(14, 4.2))
navy, mint, gold, gray = "#10243a", "#55e2bd", "#ffc790", "#aec4d6"
fig.set_facecolor(navy)
fig.subplots_adjust(left=0.05, right=0.98, bottom=0.23, top=0.75, wspace=0.28)
for ax, name, label in zip(
    axes,
    ["01    SVI smile", "02    Long call P&L", "03    Delta"],
    ["Strike", "Spot  /  USD", "Spot  /  USD"],
    strict=True,
):
    ax.set_facecolor(navy)
    ax.set_title(name, color="white", loc="left", fontsize=15, pad=17, weight="bold")
    ax.tick_params(colors=gray, length=0, pad=6)
    ax.grid(axis="y", color="#294159", lw=0.8)
    ax.spines[:].set_visible(False)
    ax.set_xlabel(label, color=gray, labelpad=8)
    ax.set_axisbelow(True)
x = np.linspace(75, 125, 101)
axes[0].plot(x, [100 * market.get_iv(k, 90) for k in x], color=mint, lw=2.5)
axes[0].yaxis.set_major_formatter("{x:.1f}%")
axes[1].plot(x, [call.price_bsm(s, rate, iv) - premium for s in x], color=mint, lw=2.5)
axes[1].plot(x, np.maximum(x - 100, 0) - premium, color=gold, ls="--", lw=1.8)
axes[1].axhline(0, color=gray, lw=0.6)
axes[2].plot(x, [call.greeks(s, rate, iv)["delta"] for s in x], color=mint, lw=2.5)
fig.text(
    0.05, 0.936, "SYNTHETIC EQUITY    /    90 DAYS    /    STRIKE 100", color=gray, weight="bold"
)
fig.text(
    0.05,
    0.032,
    "Risk curves hold the entry IV fixed. Dashed line shows expiry P&L per share.",
    color=gray,
)
fig.savefig(Path(__file__).resolve().parents[1] / "docs/images/desk.png", dpi=140)
