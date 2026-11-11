"""Download, parse and cache WHOI Ice-Tethered Profiler (ITP) and Tethered Ocean Profiler (TOP) data.

Instruments are identified by a key such as "itp120" or "top9".

ITPs  -> Level 3 (final, 1-dbar):        https://scienceweb.whoi.edu/itp/data/itpsysNN/itpNNfinal.zip
TOPs  -> Level 2 (real-time, 1-dbar):    https://scienceweb.whoi.edu/itp/data/topsysNN/topNNgrddata.zip
         (WHOI publishes no Level 3 product for TOPs, so a QC filter is applied: see _qc_level2)

Each zip holds xxxNNgrdMMMM.dat files: a header with year, decimal yearday, lon, lat, ndepths, then
named columns (pressure / temperature / salinity, plus extras such as dissolved oxygen, nobs, or
per-sample year/day in Level 2 files).
"""
from __future__ import annotations

import io
import json
import re
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
import requests

BASE_URL = "https://scienceweb.whoi.edu/itp/data/"
CACHE_DIR = Path.home() / ".itp_viewer"
CACHE_DIR.mkdir(parents=True, exist_ok=True)
CATALOG_FILE = CACHE_DIR / "catalog_v2.json"
CATALOG_MAX_AGE_S = 3 * 24 * 3600
HEADERS = {"User-Agent": "itp-viewer/1.0 (python-requests)"}
KEY_RE = re.compile(r"^(itp|top)(\d+)$")

# Which WHOI product each instrument type uses
PRODUCT = {
    "itp": dict(file="{key}final.zip", level=3, label="Level 3"),
    "top": dict(file="{key}grddata.zip", level=2, label="Level 2 (preliminary)"),
}


# --------------------------------------------------------------------------- keys
def kind(key: str) -> str:
    return KEY_RE.match(key).group(1)


def number(key: str) -> int:
    return int(KEY_RE.match(key).group(2))


def pretty(key: str) -> str:
    return f"{kind(key).upper()} {number(key)}"


def level(key: str) -> int:
    return PRODUCT[kind(key)]["level"]


def level_label(key: str) -> str:
    return PRODUCT[kind(key)]["label"]


def _sort_key(key: str):
    return (0 if kind(key) == "itp" else 1, number(key))


def _url(key: str) -> str:
    return f"{BASE_URL}{kind(key)}sys{number(key)}/" + PRODUCT[kind(key)]["file"].format(key=key)


# --------------------------------------------------------------------------- catalog
def _available(key: str) -> tuple[str, bool]:
    folder = f"{BASE_URL}{kind(key)}sys{number(key)}/"
    fname = PRODUCT[kind(key)]["file"].format(key=key)
    try:
        r = requests.get(folder + "MD5SUMS", headers=HEADERS, timeout=20)
        if r.ok and fname in r.text:
            return key, True
        # Some folders have no MD5SUMS (or an incomplete one): check the directory listing
        r = requests.get(folder, headers=HEADERS, timeout=20)
        return key, r.ok and f'href="{fname}"' in r.text
    except requests.RequestException:
        return key, False


def get_catalog(refresh: bool = False) -> list[str]:
    """Sorted keys of all ITPs with Level 3 data and all TOPs with Level 2 gridded data."""
    if not refresh and CATALOG_FILE.exists():
        data = json.loads(CATALOG_FILE.read_text())
        if time.time() - data.get("time", 0) < CATALOG_MAX_AGE_S and data.get("keys"):
            return data["keys"]
    try:
        r = requests.get(BASE_URL, headers=HEADERS, timeout=30)
        r.raise_for_status()
        keys = sorted({f"{k}{n}" for k, n in re.findall(r'href="(itp|top)sys(\d+)/"', r.text)}, key=_sort_key)
        with ThreadPoolExecutor(max_workers=16) as ex:
            results = list(ex.map(_available, keys))
        found = [k for k, ok in results if ok]
        CATALOG_FILE.write_text(json.dumps({"time": time.time(), "keys": found}))
        return found
    except requests.RequestException:
        if CATALOG_FILE.exists():
            return json.loads(CATALOG_FILE.read_text())["keys"]
        return cached_itps()


def cached_itps() -> list[str]:
    """Keys of instruments already downloaded to the local cache."""
    return sorted((p.stem for p in CACHE_DIR.glob("*.npz") if KEY_RE.match(p.stem)), key=_sort_key)


# --------------------------------------------------------------------------- dataset
@dataclass
class ITPData:
    itp: str                        # instrument key, e.g. "itp120" or "top9"
    time: pd.DatetimeIndex          # (nprof,)
    lon: np.ndarray                 # (nprof,)
    lat: np.ndarray                 # (nprof,)
    profile_id: np.ndarray          # (nprof,) WHOI profile numbers
    pres: np.ndarray                # (nz,) 1-dbar pressure grid
    temp: np.ndarray                # (nz, nprof) in-situ temperature, deg C (ITS-90)
    salt: np.ndarray                # (nz, nprof) practical salinity
    extras: dict = field(default_factory=dict)  # other columns, e.g. dissolved oxygen
    qc: dict = field(default_factory=dict)      # Level 2 QC summary


# Columns that are bookkeeping, not variables worth plotting
_SKIP = ("pressure", "temp", "sal", "nobs", "year", "day")


def _parse_grd(text: str):
    lines = text.splitlines()
    hdr_vals = lines[1].split()
    year = int(float(hdr_vals[0]))
    yday = float(hdr_vals[1])
    lon = float(hdr_vals[2]) if hdr_vals[2].lower() != "nan" else np.nan
    lat = float(hdr_vals[3]) if hdr_vals[3].lower() != "nan" else np.nan
    names = lines[2].lstrip("%").split()
    body = [ln for ln in lines[3:] if ln.strip() and not ln.startswith("%")]
    if not body:
        return None
    arr = np.loadtxt(io.StringIO("\n".join(body)), ndmin=2)
    # Multi-word names ("dissolved oxygen(umol/kg)"): merge a unit-less word into the next
    i = 0
    while len(names) > arr.shape[1] and i < len(names) - 1:
        if "(" not in names[i] and "(" in names[i + 1]:
            names[i:i + 2] = [names[i] + " " + names[i + 1]]
        else:
            i += 1
    if len(names) != arr.shape[1]:
        names = ["pressure(dbar)", "temperature(C)", "salinity"] + [
            f"col{i}" for i in range(3, arr.shape[1] - 1)] + ["nobs"]
    t = pd.Timestamp(year=year, month=1, day=1) + pd.to_timedelta(yday - 1.0, unit="D")
    return t, lon, lat, names, arr


def _download(key: str) -> bytes:
    r = requests.get(_url(key), headers=HEADERS, timeout=300)
    r.raise_for_status()
    return r.content


def _despike(a: np.ndarray, thresh: float) -> np.ndarray:
    """Mask points that differ from the 5-point running median (along depth) by more than thresh."""
    pad = np.pad(a, ((2, 2), (0, 0)), constant_values=np.nan)
    win = np.stack([pad[i:i + a.shape[0]] for i in range(5)])
    with np.errstate(invalid="ignore"):
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            med = np.nanmedian(win, axis=0)
        bad = np.abs(a - med) > thresh
    out = a.copy()
    out[bad] = np.nan
    return out


def _qc_level2(temp, salt, raw_count):
    """Conservative QC for WHOI Level 2 (real-time, not quality-controlled) data.

    Samples:
    - temperature outside -2.5..6 degC is a fill value or failed sensor (e.g. stuck at -5.98, 999.9);
      even Atlantic Water in the Arctic stays below ~4 degC
    - salinity is computed from conductivity *and* temperature, so it is dropped where T is bad
    - salinity outside 15..36 is not plausible for these Arctic upper-ocean profiles
    - single-point spikes (> 0.5 deg C or > 0.3 psu from the 5-dbar running median) are removed
    Profiles:
    - a profile where more than 25 % of its raw samples fail these checks is rejected entirely:
      the sensor was failing and the remaining values can't be trusted
    """
    n0 = int(np.isfinite(temp).sum() + np.isfinite(salt).sum())
    t_bad = ~np.isfinite(temp) | (temp < -2.5) | (temp > 6)
    temp = np.where(t_bad, np.nan, temp)
    salt = np.where(t_bad | (salt < 15) | (salt > 36), np.nan, salt)
    temp = _despike(temp, 0.5)
    salt = _despike(salt, 0.3)
    good = np.isfinite(temp).sum(0) + np.isfinite(salt).sum(0)
    with np.errstate(invalid="ignore", divide="ignore"):
        contaminated = (1 - good / np.maximum(raw_count, 1)) > 0.25
    temp[:, contaminated] = np.nan
    salt[:, contaminated] = np.nan
    n1 = int(np.isfinite(temp).sum() + np.isfinite(salt).sum())
    return temp, salt, (1 - n1 / n0) if n0 else 1.0


def _build(key: str) -> ITPData:
    z = zipfile.ZipFile(io.BytesIO(_download(key)))
    files = sorted(n for n in z.namelist() if re.search(r"grd\d+\.dat$", n))
    profs = []
    for fn in files:
        parsed = _parse_grd(z.read(fn).decode(errors="replace"))
        if parsed is None:
            continue
        pid = int(re.search(r"grd(\d+)\.dat$", fn).group(1))
        profs.append((pid, *parsed))
    if not profs:
        raise ValueError(f"{pretty(key)}: no profiles found in {_url(key).rsplit('/', 1)[-1]}")

    def col(names_l, prefix, default=None):
        return next((i for i, nm in enumerate(names_l) if nm.startswith(prefix)), default)

    profs.sort(key=lambda p: p[1])
    pmax = max(np.nanmax(p[5][:, col([x.lower() for x in p[4]], "pressure", 0)]) for p in profs)
    pres = np.arange(0, int(np.ceil(min(pmax, 6000))) + 1, dtype=float)
    nz, n = len(pres), len(profs)

    temp = np.full((nz, n), np.nan)
    salt = np.full((nz, n), np.nan)
    extras: dict[str, np.ndarray] = {}
    for j, (pid, t, lon, lat, names, arr) in enumerate(profs):
        names_l = [x.lower() for x in names]
        ip = col(names_l, "pressure", 0)
        it = col(names_l, "temp")
        is_ = col(names_l, "sal")
        p = arr[:, ip]
        ok = np.isfinite(p) & (p >= 0) & (p < nz)
        k = np.round(p[ok]).astype(int)
        if it is not None:
            temp[k, j] = arr[ok, it]
        if is_ is not None:
            salt[k, j] = arr[ok, is_]
        for i, nm in enumerate(names):
            if i in (ip, it, is_) or names_l[i].startswith(_SKIP):
                continue
            extras.setdefault(nm, np.full((nz, n), np.nan))[k, j] = arr[ok, i]

    # Sentinel/absurd values are missing in every product
    temp[(temp < -3) | (temp > 40)] = np.nan
    salt[(salt < 0) | (salt > 42)] = np.nan
    for v in extras.values():
        v[np.abs(v) > 1e5] = np.nan

    qc = {}
    if level(key) == 2:
        raw_count = np.array([2 * len(p[5]) for p in profs])  # T and S samples present in the file
        temp, salt, frac = _qc_level2(temp, salt, raw_count)
        qc["removed_fraction"] = round(float(frac), 4)

    # Keep only profiles with usable data (Level 2 files contain many empty/failed casts)
    keep = (np.isfinite(temp).sum(0) >= 10) & (np.isfinite(salt).sum(0) >= 10)
    if level(key) == 2:
        qc["profiles_total"], qc["profiles_kept"] = int(n), int(keep.sum())
    min_profiles = 20 if level(key) == 2 else 1
    if keep.sum() < min_profiles:
        raise ValueError(f"no usable data: only {int(keep.sum())} of {n} profiles pass quality control. WHOI's "
                         f"Level 2 file for this instrument is mostly fill values or failed-sensor readings.")
    good_rows = np.where(np.isfinite(salt[:, keep]).any(axis=1) | np.isfinite(temp[:, keep]).any(axis=1))[0]
    last = good_rows.max() + 1
    return ITPData(
        itp=key,
        time=pd.DatetimeIndex([p[1] for p in profs])[keep],
        lon=np.array([p[2] for p in profs])[keep],
        lat=np.array([p[3] for p in profs])[keep],
        profile_id=np.array([p[0] for p in profs])[keep],
        pres=pres[:last],
        temp=temp[:last, keep],
        salt=salt[:last, keep],
        extras={k: v[:last, keep] for k, v in extras.items() if np.isfinite(v[:last, keep]).any()},
        qc=qc,
    )


def _save(d: ITPData):
    np.savez_compressed(
        CACHE_DIR / f"{d.itp}.npz",
        time=d.time.values.astype("datetime64[ns]").astype(np.int64),
        lon=d.lon, lat=d.lat, profile_id=d.profile_id, pres=d.pres,
        temp=d.temp.astype(np.float32), salt=d.salt.astype(np.float32),
        extra_names=np.array(list(d.extras.keys()), dtype=object),
        qc=np.array(json.dumps(d.qc)),
        **{f"extra_{i}": v.astype(np.float32) for i, v in enumerate(d.extras.values())},
    )


def _load(path: Path) -> ITPData:
    f = np.load(path, allow_pickle=True)
    names = list(f["extra_names"])
    return ITPData(
        itp=path.stem,
        time=pd.DatetimeIndex(f["time"].astype("datetime64[ns]")),
        lon=f["lon"], lat=f["lat"], profile_id=f["profile_id"], pres=f["pres"],
        temp=f["temp"].astype(float), salt=f["salt"].astype(float),
        extras={nm: f[f"extra_{i}"].astype(float) for i, nm in enumerate(names)},
        qc=json.loads(str(f["qc"])) if "qc" in f.files else {},
    )


_MEM: dict[str, ITPData] = {}


def load_itp(key: str) -> ITPData:
    """Load an instrument from memory, disk cache, or WHOI (downloading once)."""
    if key in _MEM:
        return _MEM[key]
    path = CACHE_DIR / f"{key}.npz"
    if path.exists():
        d = _load(path)
    else:
        d = _build(key)
        _save(d)
    if len(_MEM) > 6:
        _MEM.pop(next(iter(_MEM)))
    _MEM[key] = d
    return d
