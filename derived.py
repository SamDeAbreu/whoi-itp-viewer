"""Derived oceanographic quantities for gridded ITP data (TEOS-10 via gsw).

All 2-D arrays are shaped (nz, nprof) on the 1-dbar pressure grid.
"""
from __future__ import annotations

from dataclasses import dataclass

import gsw
import numpy as np

CP0 = 3991.86795711963  # J kg-1 K-1, TEOS-10 cp0 used with Conservative Temperature


@dataclass
class Params:
    dsig: float = 0.1            # MLD density threshold, kg m-3
    p_ref: float = 0.0           # MLD reference pressure; 0 = shallowest good sample
    isohaline: float = 32.0      # deeper isohaline for mixed-layer deepening potential
    n2_smooth: int = 5           # N^2 running-mean window (dbar)
    hc_top: float = 0.0          # heat content: top of layer (dbar); 0 = surface/shallowest
    hc_bot: float = 100.0        # heat content: bottom of layer (dbar)
    aw_min_p: float = 150.0      # search Atlantic Water T max below this pressure


def _nan_running_mean(a: np.ndarray, w: int) -> np.ndarray:
    """NaN-aware running mean along axis 0."""
    if w <= 1:
        return a
    good = np.isfinite(a)
    v = np.where(good, a, 0.0)
    k = np.ones(w)
    num = np.apply_along_axis(lambda c: np.convolve(c, k, mode="same"), 0, v)
    den = np.apply_along_axis(lambda c: np.convolve(c, k, mode="same"), 0, good.astype(float))
    out = np.where(den > 0, num / np.maximum(den, 1), np.nan)
    out[~good] = np.nan
    return out


def _first_index(mask: np.ndarray) -> np.ndarray:
    """Index of first True along axis 0, -1 where none."""
    idx = np.argmax(mask, axis=0)
    idx[~mask.any(axis=0)] = -1
    return idx


def base_fields(pres, temp, salt, lon, lat) -> dict:
    """Fields that don't depend on user parameters (except N^2 smoothing, done later)."""
    nz, n = temp.shape
    P = np.broadcast_to(pres[:, None], (nz, n))
    LON = np.broadcast_to(np.nan_to_num(lon, nan=np.nanmean(lon))[None, :], (nz, n))
    LAT = np.broadcast_to(np.nan_to_num(lat, nan=np.nanmean(lat))[None, :], (nz, n))
    SA = gsw.SA_from_SP(salt, P, LON, LAT)
    CT = gsw.CT_from_t(SA, temp, P)
    sig0 = gsw.sigma0(SA, CT)
    tf = gsw.t_freezing(SA, P, 0)
    ctf = gsw.CT_freezing(SA, P, 0)
    rho = gsw.rho(SA, CT, P)
    # N^2 on mid-points, then interpolate back onto the grid
    n2_mid, p_mid = gsw.Nsquared(SA, CT, P, LAT, axis=0)
    n2 = np.full_like(temp, np.nan)
    n2[1:-1] = 0.5 * (n2_mid[:-1] + n2_mid[1:])
    depth = -gsw.z_from_p(pres, float(np.nanmean(lat)))
    return dict(SA=SA, CT=CT, sig0=sig0, TmTf=temp - tf, CTmCTf=CT - ctf, rho=rho,
                N2_raw=n2, depth=depth)


def n2_smoothed(base: dict, w: int) -> np.ndarray:
    return _nan_running_mean(base["N2_raw"], int(w))


def _interp_crossing(pres, F, good, ik, target, p_floor):
    """Vectorised linear interpolation of where F reaches `target`, between the previous good sample
    and the first-crossing index ik (-1 = none). If the previous good sample is shallower than p_floor
    (or missing), the crossing level itself is returned."""
    nz, n = F.shape
    out = np.full(n, np.nan)
    cols = np.where(ik > 0)[0]
    if cols.size == 0:
        return out
    idx = np.where(good, np.arange(nz)[:, None], -1)
    prev_good = np.maximum.accumulate(idx, axis=0)          # last good index at or above each level
    k = ik[cols]
    kp = prev_good[k - 1, cols]
    pk = pres[k]
    out[cols] = pk
    ok = kp >= 0
    if p_floor is not None:
        ok &= pres[np.clip(kp, 0, None)] >= p_floor[cols]
    c, k, kp = cols[ok], k[ok], kp[ok]
    s0, s1 = F[kp, c], F[k, c]
    with np.errstate(invalid="ignore", divide="ignore"):
        f = np.where(s1 != s0, (target[c] - s0) / (s1 - s0), 0.0)
    out[c] = pres[kp] + f * (pres[k] - pres[kp])
    return out


def mixed_layer(pres, temp, salt, base: dict, prm: Params) -> dict:
    """MLD (density threshold), ML T/S, isohaline depth and deepening potential."""
    sig = base["sig0"]
    nz, n = sig.shape
    good = np.isfinite(sig)
    P = pres[:, None]

    # Reference level: first good sample at/below p_ref
    ref_mask = good & (P >= prm.p_ref)
    iref = _first_index(ref_mask)
    cols = np.arange(n)
    sig_ref = np.where(iref >= 0, sig[np.clip(iref, 0, None), cols], np.nan)
    p_ref = np.where(iref >= 0, pres[np.clip(iref, 0, None)], np.nan)

    # Profiles whose shallowest good sample is far below the reference level can't resolve the ML
    too_deep = p_ref > prm.p_ref + 15
    sig_ref[too_deep] = np.nan
    target = sig_ref + prm.dsig
    below = good & (P > p_ref[None, :]) & (sig >= target[None, :])
    ib = _first_index(below)
    mld = _interp_crossing(pres, sig, good, ib, target, p_ref)

    in_ml = (P <= mld[None, :]) & np.isfinite(salt)
    with np.errstate(invalid="ignore"):
        ml_s = np.where(in_ml.any(0), np.nansum(np.where(in_ml, salt, 0), 0) / in_ml.sum(0), np.nan)
        in_mlt = (P <= mld[None, :]) & np.isfinite(temp)
        ml_t = np.where(in_mlt.any(0), np.nansum(np.where(in_mlt, temp, 0), 0) / in_mlt.sum(0), np.nan)
        ml_tmtf = np.where(in_mlt.any(0),
                           np.nansum(np.where(in_mlt, base["TmTf"], 0), 0) / in_mlt.sum(0), np.nan)
        ml_sig = np.where(in_ml.any(0), np.nansum(np.where(in_ml, sig, 0), 0) / in_ml.sum(0), np.nan)

    # Depth of isohaline below the ML (first crossing S >= S*), interpolated
    sal_ok = np.isfinite(salt)
    cross = sal_ok & (P > np.nan_to_num(mld, nan=1e9)[None, :]) & (salt >= prm.isohaline)
    ic = _first_index(cross)
    p_iso = _interp_crossing(pres, salt, sal_ok, ic, np.full(n, prm.isohaline), None)
    p_iso = np.fmax(p_iso, mld)  # interpolation can't place the isohaline inside the ML
    # ML already saltier than S*: isohaline is inside the mixed layer -> no meaningful distance
    p_iso[ml_s >= prm.isohaline] = np.nan

    return dict(MLD=mld, ML_S=ml_s, ML_T=ml_t, ML_TmTf=ml_tmtf, ML_sig0=ml_sig,
                p_ref=p_ref, P_iso=p_iso, ML_deepening=p_iso - mld)


def heat_content(pres, base: dict, prm: Params) -> np.ndarray:
    """Heat content relative to freezing between hc_top and hc_bot, MJ m-2.

    H = integral rho * cp0 * (CT - CT_freezing) dz, with dz ~ dp / (rho g) -> integral cp0 (CT-CTf) dp / g.
    If the profile's shallowest good sample is deeper than hc_top, the value there is extended upward.
    Returns NaN where more than 10 % of the layer is missing.
    """
    sel = (pres >= prm.hc_top) & (pres <= prm.hc_bot)
    if sel.sum() < 2:
        return np.full(base["CT"].shape[1], np.nan)
    x = base["CTmCTf"][sel].copy()
    # Extend shallowest good value upward (ITPs usually stop ~5-7 dbar below the ice)
    first = _first_index(np.isfinite(x))
    for j in np.where(first > 0)[0]:
        if pres[sel][first[j]] - prm.hc_top < 15:
            x[:first[j], j] = x[first[j], j]
    frac_missing = np.mean(~np.isfinite(x), axis=0)
    dp = 1e4  # 1 dbar in Pa
    H = CP0 * np.nansum(x, axis=0) * dp / gsw.grav(80.0, 0) / 1e6
    H[frac_missing > 0.1] = np.nan
    return H


def atlantic_water_core(pres, base: dict, prm: Params):
    sel = pres >= prm.aw_min_p
    ct = base["CT"][sel]
    ok = np.isfinite(ct).sum(0) > 10
    i = np.nanargmax(np.where(np.isfinite(ct), ct, -99), axis=0)
    tmax = np.where(ok, ct[i, np.arange(ct.shape[1])], np.nan)
    pmax = np.where(ok, pres[sel][i], np.nan)
    # A "core" that sits at the bottom of the profile is not resolved
    fin = np.isfinite(ct)
    last = ct.shape[0] - 1 - np.argmax(fin[::-1], axis=0)
    bottom = np.where(ok, pres[sel][last], np.nan)
    unresolved = pmax >= bottom - 5
    tmax[unresolved] = np.nan
    pmax[unresolved] = np.nan
    return tmax, pmax
