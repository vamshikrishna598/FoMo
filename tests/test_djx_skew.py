from datetime import date
import numpy as np
import pytest

from hosted import traded as t


def test_terminal_variance_and_effective_correlation():
    w=np.array([.4,.35,.25])
    v=np.array([.24,.31,.22])
    c=np.eye(3)*.5+.5
    for iv in (.17,.235):
        fitted,rho=t.match_correlation(w,v,c,.15,iv)
        assert np.linalg.eigvalsh(fitted).min()>=-1e-10
        assert np.allclose(np.diag(fitted),1)
        assert w@np.expm1(np.outer(v,v)*fitted*.15)@w==pytest.approx(np.expm1(iv**2*.15))
        assert rho==pytest.approx(fitted[0,1])
    with pytest.raises(ValueError,match='Unattainable'):
        t.match_correlation(w,v,c,.15,.6)


def test_skew_interpolates_exact_expiry_and_rejects_bad_data():
    d=date(2026,12,29)
    e=date(2027,1,15)
    chain=[(e,k,side,b,a) for k,side,b,a in [
        (499,'call',8.10,9.75),(499,'put',2.45,3.10),
        (504,'call',4.75,6.15),(504,'put',3.85,5.30),
        (509,'call',2.36,3.45),(509,'put',6.10,8.10)]]
    def curve(rows,targets):
        return t.dia_skew(d,e,503.8,504.5594,.0434,.0158,rows,targets)
    put,call,same=curve(chain,[(500,'put'),(505,'call'),(500,'call')])
    assert put==same and put[0]>call[0] and put[1]
    assert .115<put[0]<.121
    with pytest.raises(ValueError,match='Unbracketed'):
        curve(chain[:-1]+[(date(2027,1,22),509,'put',6.10,8.10)],[(505,'call')])
    with pytest.raises(ValueError,match='Inconsistent'):
        curve([(e,499,'call',12.,13.)]+chain[1:],[(500,'put')])
