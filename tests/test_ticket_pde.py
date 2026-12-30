import pytest

from hosted.app import calculate


@pytest.mark.parametrize(
    "side,k,d,v,q,gamma,pv",
    [
        ("put", 100, 90, 0.2, 0.01, 0.0412985894, 3.6378224482),
        ("call", 105, 180, 0.3, 0.05, 0.0186213201, 6.0371318420),
    ],
)
def test_american_ticket_preserves_tree_price_and_uses_pde(side, k, d, v, q, gamma, pv):
    # QuantLib finite differences, 1200 x 1200 with a 1% centered spot bump.
    row = calculate("american", 100, k, d, 0.04, v, side, 85, 0.4, 0.02, 0.25, q, 100, 0.25, 0.02)
    assert row["price"] == pytest.approx(pv)
    assert row["stats"]["Gamma"] == pytest.approx(gamma, rel=0.05)
