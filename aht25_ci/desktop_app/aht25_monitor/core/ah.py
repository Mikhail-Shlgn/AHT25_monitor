import math

def absolute_humidity(t, rh):
    if t is None or rh is None or t <= -243.5:
        return None
    return (rh / 100.0) * 6.112 * math.exp(17.67 * t / (t + 243.5)) * 2.1674 / (273.15 + t)

def temperature_from_ah(ah, rh, *, lo=-80.0, hi=100.0, iterations=100):
    """Numerically invert AH(T,RH) by bisection. Returns None if impossible."""
    if ah is None or rh is None or rh <= 0 or rh > 100 or ah < 0:
        return None
    f_lo = absolute_humidity(lo, rh) - ah
    f_hi = absolute_humidity(hi, rh) - ah
    if f_lo * f_hi > 0:
        return None
    for _ in range(iterations):
        mid = (lo + hi) / 2
        fm = absolute_humidity(mid, rh) - ah
        if abs(fm) < 1e-9:
            return mid
        if f_lo * fm <= 0:
            hi, f_hi = mid, fm
        else:
            lo, f_lo = mid, fm
    return (lo + hi) / 2
