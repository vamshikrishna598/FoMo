"""Same-expiry, forward-preserving two-lognormal calibration to SPXW premiums."""
from dataclasses import dataclass
from math import exp, isfinite, log, pi, sqrt

from scipy.optimize import brentq, least_squares
from scipy.special import ndtr

from .smile_dynamics import remaining
from .spx_smile import WINGS, black


def phi(x):
    return exp(-.5*x*x)/sqrt(2*pi)


@dataclass(frozen=True)
class Mixture:
    forward: float
    parts: tuple

    def premium(self,k,side):
        return sum(p*black(f,k,w,side) for p,f,w in self.parts)

    def tail(self,k):
        return sum(p*ndtr(log(f/k)/w-w/2) for p,f,w in self.parts)

    def density(self,k):
        return sum(p*phi(log(f/k)/w-w/2)/(k*w) for p,f,w in self.parts)

    def smile(self,k):
        """Recover w = total deviation and both log-strike derivatives via call spreads."""
        f=self.forward
        side='c' if k>=f else 'p'
        v=self.premium(k,side)
        w=brentq(lambda z:black(f,k,z,side)-v,1e-8,1.,xtol=1e-14)
        x=log(k/f)
        d2=-x/w-w/2
        if phi(d2)<1e-10:
            raise ValueError('Vega too small for stable slope')
        slope=(ndtr(d2)-self.tail(k))/phi(d2)
        curvature=(k*w*self.density(k)/phi(d2)-(1-x*slope/w)**2+(.5*w*slope)**2)/w
        return w,slope,curvature


def calibrate(prior,center,marks,extra=()):
    """Fit a compact component plus a wider one, using no binary observations."""
    f=prior.forward
    unit=prior.coef[0]
    quotes=[(center+o,side,v/prior.discount) for (side,o),v in zip(WINGS,marks,strict=True)
            if o or side=='c']
    quotes.extend((center+o,'c' if o>0 else 'p',v/prior.discount) for o,v in extra)

    def make(params):
        p,d,narrow,wide=map(float,params)
        # Component means average to the parity forward for every parameter vector.
        return Mixture(f,((p,f*(1+(1-p)*d*unit),unit*narrow),
                          (1-p,f*(1-p*d*unit),unit*wide)))

    def residual(params):
        mix=make(params)
        return [mix.premium(k,side)-px for k,side,px in quotes]

    result=least_squares(residual,[.7,.4,.7,1.5],
                         bounds=([.05,-2,.15,1],[.95,2,1,5]),max_nfev=300)
    mix=make(result.x)
    if not result.success or any(f<=0 or w<=0 for p,f,w in mix.parts):
        raise ValueError('Invalid mixture fit')
    return mix


@dataclass(frozen=True)
class StickyDensity:
    mix: Mixture
    opening: float
    ratio: float
    lo: float
    hi: float

    def shape(self,k):
        if not self.lo<=k<=self.hi:
            raise ValueError('Strike outside observed smile')
        ref=self.mix.forward*exp(log(k/self.opening)/self.ratio)
        w,b,c=self.mix.smile(ref)
        return self.ratio*w,b,c/self.ratio


def point(shape,f,k,scale):
    """Undiscounted tail and density after the same sticky-strike transport as the baseline."""
    w,b,c=(v*scale for v in shape)
    x=log(k/f)
    d2=-x/w-w/2
    g=(1-x*b/w)**2-(w*b/2)**2+w*c
    tail=ndtr(d2)-phi(d2)*b
    density=phi(d2)*g/(k*w)
    if not (isfinite(density) and density>=0 and 0<=tail<=1):
        raise ValueError('Transport violates probability bounds')
    return float(tail),density


def range_grid(surface,low):
    return [(low+i/2,surface.shape(low+i/2)) for i in range(51)]


def range_value(grid,spot,elapsed,duration,clock,rate=.0434,yield_=.015):
    years=(duration-elapsed)/(365*86400)
    f=spot*exp((rate-yield_)*years)
    scale=sqrt(remaining(clock,elapsed,duration))
    if not 0<scale<=1:
        raise ValueError('Invalid variance share')
    tails=[point(shape,f,k,scale)[0] for k,shape in grid]
    if any(a<b for a,b in zip(tails,tails[1:])):
        raise ValueError('Nonmonotone tail')
    return exp(-rate*years)*(tails[0]-tails[-1])


def replay(surface,inputs,low,duration,clock,start,book):
    grid=range_grid(surface,low)
    values=[range_value(grid,spot,t,duration,clock) for spot,t,n in inputs]
    units=sum(n for spot,t,n in inputs)
    result={'model':sum(p*r[2] for p,r in zip(values,inputs,strict=True))/units}
    # Attach benchmark quotes only after pricing. Compare prices on exactly
    # the same sub-sample when the target book misses a trade minute.
    volume=value=bid=ask=0.
    count=0
    for p,(_,elapsed,n) in zip(values,inputs,strict=True):
        stamp=int((start+elapsed)//60)*60
        if stamp in book:
            b,a=book[stamp]
            count+=1
            volume+=n
            value+=n*p
            bid+=n*b
            ask+=n*a
    if count:
        result.update(quoted=count,quotedModel=value/volume,bid=bid/volume,ask=ask/volume)
    return result
