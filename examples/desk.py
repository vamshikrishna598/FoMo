"""A synthetic smile, its European call and two independent controls."""

from derivpricing.instruments.equity import EuropeanOption
from derivpricing.marketdata.resolution import create_demo_snapshot
from derivpricing.pnl.demo import run_demo_case
from derivpricing.valuation_control.demo import run_case

market = create_demo_snapshot("DEMO")
iv = market.get_iv(100, 90, model="svi")
call = EuropeanOption(100, 90, "call")
pv = call.price_bsm(market.spot, market.get_rate(90), iv)
print(f"90d call   IV {iv:.3%}   PV {pv:.4f}")
print("Missing coupon", run_demo_case(15)["exceptions"][0]["category"])
ipv = run_case(24)["run"]
print(f"IPV   net {ipv['net_discrepancy']:.2f}   gross {ipv['gross_discrepancy']:.2f}")
