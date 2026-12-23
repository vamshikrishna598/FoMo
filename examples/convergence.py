"""Compare two numerical methods against the same European call benchmark."""

from derivpricing.instruments.equity import EuropeanOption


def convergence():
    call = EuropeanOption(100, 365, "call")
    market = dict(spot=100, rate=0.04, vol=0.25, q=0.01)
    reference = call.price_bsm(**market)
    for n in (50, 100, 200, 400, 800):
        tree = call.price_binomial(**market, steps=n)
        pde = call.price_pde(**market, space_steps=2 * n, time_steps=n)
        yield n, reference, tree, abs(tree - reference), pde, abs(pde - reference)


if __name__ == "__main__":
    print("steps,bsm,crr,crr_abs_error,pde,pde_abs_error")
    for steps, *values in convergence():
        print(steps, *(f"{v:.8f}" for v in values), sep=",")
