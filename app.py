"""ITP Viewer: an Ocean-Data-View-style browser for WHOI Ice-Tethered Profiler data.

Run:  python app.py      then open http://127.0.0.1:8050
"""
from __future__ import annotations

import re
import warnings
from functools import lru_cache

import numpy as np
import pandas as pd
import plotly.colors as pc
import plotly.graph_objects as go
import plotly.io as pio
from plotly.subplots import make_subplots
from dash import Dash, Input, Output, State, Patch, ctx, dcc, html, no_update

import derived as dv
import itp_data as io_itp

PALETTE = ["#ff6b6b", "#4dabf7", "#69db7c", "#b197fc", "#ffa94d", "#3bc9db", "#f783ac", "#d8b384"]

# Dark plot theme matched to the page (assets/style.css)
BG, GRID, TEXT, MUTED, LINE = "#161b22", "#262d36", "#c9d1d9", "#8b949e", "#58a6ff"
_t = go.layout.Template(pio.templates["plotly_dark"])
_t.layout.update(paper_bgcolor=BG, plot_bgcolor=BG, font=dict(color=TEXT, size=11),
                 hoverlabel=dict(bgcolor="#21262d", bordercolor="#30363d", font=dict(color=TEXT)))
for ax in ("xaxis", "yaxis"):
    _t.layout[ax].update(gridcolor=GRID, zerolinecolor="#30363d", linecolor="#30363d", tickcolor="#30363d",
                         ticklabelstandoff=4)  # keeps x and y tick labels apart at the corner
pio.templates["itp_dark"] = _t
TEMPLATE = "itp_dark"
MAX_HELD = 8

# --------------------------------------------------------------------------- variable registry
# key: (label, units, colorscale)
SECTION_VARS = {
    "salt": ("Practical salinity", "", "haline"),
    "temp": ("Temperature", "°C", "thermal"),
    "SA": ("Absolute salinity SA", "g/kg", "haline"),
    "CT": ("Conservative temperature Θ", "°C", "thermal"),
    "sig0": ("Potential density σθ", "kg/m³", "dense"),
    "TmTf": ("T − T_freezing", "°C", "thermal"),
    "N2": ("Buoyancy frequency N²", "s⁻²", "deep"),
    "logN2": ("log₁₀ N²", "log₁₀ s⁻²", "deep"),
}
SERIES_VARS = {
    "MLD": ("Mixed-layer depth", "m", True),
    "ML_S": ("Mixed-layer salinity", "", False),
    "ML_T": ("Mixed-layer temperature", "°C", False),
    "ML_TmTf": ("ML T − T_freezing", "°C", False),
    "ML_sig0": ("Mixed-layer σθ", "kg/m³", False),
    "P_iso": ("Isohaline depth", "m", True),
    "ML_deepening": ("Δ ML deepening potential (from window start)", "m", False),
    "ML_deepening_abs": ("ML deepening potential (isohaline − MLD)", "m", False),
    "HC": ("Heat content rel. freezing", "MJ/m²", False),
    "N2max": ("Max N² (halocline strength)", "s⁻²", False),
    "pN2max": ("Depth of max N²", "m", True),
    "AW_T": ("Atlantic Water core Θ", "°C", False),
    "AW_p": ("Atlantic Water core depth", "m", True),
}
PROFILE_VARS = ["temp", "salt", "sig0", "N2", "CT", "SA", "TmTf"]


# --------------------------------------------------------------------------- computation cache
BASE_VERSION = 1


@lru_cache(maxsize=6)
def base_for(itp: int) -> dict:
    """TEOS-10 fields; computed once per ITP and cached on disk (float32) next to the data."""
    path = io_itp.CACHE_DIR / f"{itp}_derived_v{BASE_VERSION}.npz"
    if path.exists():
        try:
            f = np.load(path)
            return {k: (f[k] if k == "depth" else f[k].astype(float)) for k in f.files}
        except Exception:  # noqa: BLE001 - corrupt cache, rebuild
            pass
    d = io_itp.load_itp(itp)
    b = dv.base_fields(d.pres, d.temp, d.salt, d.lon, d.lat)
    b.pop("rho", None)
    np.savez_compressed(path, **{k: (v if k == "depth" else v.astype(np.float32)) for k, v in b.items()})
    return b


@lru_cache(maxsize=12)
def n2_for(itp: int, w: int) -> np.ndarray:
    return dv.n2_smoothed(base_for(itp), w)


def params_from(vals) -> dv.Params:
    dsig, pref, iso, n2w, hct, hcb, awp = [(np.nan if v is None else v) for v in vals]
    p = dv.Params()
    p.dsig = float(dsig) if np.isfinite(dsig) else p.dsig
    p.p_ref = float(pref) if np.isfinite(pref) else p.p_ref
    p.isohaline = float(iso) if np.isfinite(iso) else p.isohaline
    p.n2_smooth = int(n2w) if np.isfinite(n2w) and n2w >= 1 else p.n2_smooth
    p.hc_top = float(hct) if np.isfinite(hct) else p.hc_top
    p.hc_bot = float(hcb) if np.isfinite(hcb) else p.hc_bot
    p.aw_min_p = float(awp) if np.isfinite(awp) else p.aw_min_p
    return p


@lru_cache(maxsize=24)
def series_for(itp: int, prm_tuple: tuple) -> dict:
    prm = dv.Params(*prm_tuple)
    d = io_itp.load_itp(itp)
    b = base_for(itp)
    ml = dv.mixed_layer(d.pres, d.temp, d.salt, b, prm)
    n2 = n2_for(itp, prm.n2_smooth)
    sel = d.pres > 10  # ignore the near-surface/ice-contact noise when finding max N²
    n2s = np.where(np.isfinite(n2[sel]), n2[sel], -np.inf)
    i = np.argmax(n2s, axis=0)
    ok = np.isfinite(n2[sel]).any(0)
    n2max = np.where(ok, n2[sel][i, np.arange(n2.shape[1])], np.nan)
    pn2max = np.where(ok, d.pres[sel][i], np.nan)
    aw_t, aw_p = dv.atlantic_water_core(d.pres, b, prm)
    out = dict(ml)
    out.update(HC=dv.heat_content(d.pres, b, prm), N2max=n2max, pN2max=pn2max, AW_T=aw_t, AW_p=aw_p)
    # Convert pressure-like quantities to depth (m)
    for k in ("MLD", "P_iso", "pN2max", "AW_p"):
        out[k] = p2z(out[k], d)
    out["ML_deepening"] = out["P_iso"] - out["MLD"]
    out["ML_deepening_abs"] = out["ML_deepening"]
    return out


RELATIVE = {"ML_deepening": "ML_deepening_abs"}  # series shown relative to their first value in the window


def baseline_index(ser, k, i0, i1):
    """Profile index of the first finite value of a 'relative' series inside the active date window [i0, i1)."""
    fin = np.where(np.isfinite(ser[RELATIVE[k]][i0:i1]))[0]
    return i0 + int(fin[0]) if fin.size else None


def series_values(ser, k, i0, i1):
    """Full-length array for series k. 'Relative' series have their value at the start of the active date
    window [i0, i1) removed, so they read 0 at the first valid profile of that window."""
    if k not in RELATIVE:
        return ser[k]
    v = ser[RELATIVE[k]]
    ib = baseline_index(ser, k, i0, i1)
    return v - v[ib] if ib is not None else v * np.nan


def p2z(p, d):
    return np.interp(p, d.pres, base_for(d.itp)["depth"], left=np.nan, right=np.nan)


def field(itp: int, key: str, n2w: int) -> np.ndarray:
    d = io_itp.load_itp(itp)
    if key == "temp":
        return d.temp
    if key == "salt":
        return d.salt
    if key == "N2":
        return n2_for(itp, n2w)
    if key == "logN2":
        n2 = n2_for(itp, n2w)
        with np.errstate(invalid="ignore", divide="ignore"):
            return np.where(n2 > 0, np.log10(n2), np.nan)
    if key in d.extras:
        return d.extras[key]
    return base_for(itp)[key]


def var_meta(key):
    if key in SECTION_VARS:
        return SECTION_VARS[key]
    m = re.match(r"(.*?)\((.*)\)", key)
    return (m.group(1).strip().capitalize(), m.group(2), "viridis") if m else (key, "", "viridis")


# --------------------------------------------------------------------------- display helpers
def _block_nanmean(a, size, axis):
    """NaN-mean over consecutive blocks of `size` along `axis` (last block may be shorter)."""
    if size <= 1:
        return a
    n = a.shape[axis]
    pad = (-n) % size
    if pad:
        widths = [(0, 0)] * a.ndim
        widths[axis] = (0, pad)
        a = np.pad(a.astype(float), widths, constant_values=np.nan)
    shape = list(a.shape)
    shape[axis:axis + 1] = [shape[axis] // size, size]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        return np.nanmean(a.reshape(shape), axis=axis + 1)


# Display resolution: about what the panels can show; more only costs transfer and render time
MAX_COLS, MAX_ROWS = 600, 220


@lru_cache(maxsize=48)
def section_grid(itp, key, n2w, mindepth, maxdepth, i0, i1):
    d = io_itp.load_itp(itp)
    return decimate(d, field(itp, key, n2w), maxdepth, mindepth, i0, i1)


def decimate(d, Z, maxdepth, mindepth=0, i0=0, i1=None, max_cols=MAX_COLS, max_rows=MAX_ROWS):
    depth = base_for(d.itp)["depth"]
    i1 = Z.shape[1] if i1 is None else i1
    rows = np.where((depth <= maxdepth) & (depth >= mindepth))[0]
    sz = max(1, int(np.ceil(len(rows) / max_rows)))
    Zr = _block_nanmean(Z[rows[0]:rows[-1] + 1, i0:i1], sz, 0)
    y = _block_nanmean(depth[rows[0]:rows[-1] + 1][:, None], sz, 0)[:, 0]
    times = d.time[i0:i1]
    n = Zr.shape[1]
    st = max(1, int(np.ceil(n / max_cols)))
    if st > 1:
        # Bin-average groups of st profiles so shallow/missing profiles don't punch holes in the section
        z = _block_nanmean(Zr, st, 1)
        tv = times.values.astype("int64").astype(float)
        t = pd.DatetimeIndex(_block_nanmean(tv[None, :], st, 1)[0].astype("int64"))
    else:
        z, t = Zr, times
    # Fill short runs of missing profiles (<= 3 columns) by interpolating in time
    if z.shape[1] > 4:
        z = pd.DataFrame(z.T).interpolate(axis=0, limit=3, limit_area="inside").to_numpy().T
    # Break the plot across long time gaps instead of interpolating over them
    if len(t) > 3:
        dt = np.diff(t.values).astype("timedelta64[s]").astype(float)
        med = np.median(dt)
        gaps = np.where(dt > max(6 * med, 3 * 86400))[0]
        if len(gaps):
            tt = list(t)
            zz = list(z.T)
            for g in gaps[::-1]:
                mid = t[g] + (t[g + 1] - t[g]) / 2
                tt.insert(g + 1, mid)
                zz.insert(g + 1, np.full(z.shape[0], np.nan))
            t = pd.DatetimeIndex(tt)
            z = np.array(zz).T
    return t, y, z.astype(np.float32)


def robust_range(z, lo, hi):
    finite = z[np.isfinite(z)]
    if finite.size == 0:
        return 0, 1
    a, b = np.percentile(finite, [1, 99])
    a = a if lo is None else lo
    b = b if hi is None else hi
    if b <= a:
        b = a + 1e-6
    return float(a), float(b)


def depth_range(mindepth, maxdepth, itp=None):
    """(min, max) depth to plot; with an instrument key the max is capped at its deepest data
    (TOPs only reach ~200 m), so the setting itself is left alone when switching instruments."""
    lo = float(mindepth) if mindepth is not None else 0.0
    hi = float(maxdepth) if maxdepth is not None else 400.0
    if itp is not None:
        hi = min(hi, float(base_for(itp)["depth"][-1]))
    if hi <= lo:
        hi = lo + 10
    return lo, hi


PROFILE_TITLES = {"temp": "T (°C)", "salt": "S", "sig0": "σθ (kg/m³)", "N2": "N² (10⁻⁴ s⁻²)", "CT": "Θ (°C)",
                  "SA": "SA (g/kg)", "TmTf": "T−T_f (°C)", "logN2": "log₁₀N²"}


def fmt(v, spec, unit=""):
    """Number for display, or an en dash when it is missing."""
    return f"{v:{spec}}{unit}" if v is not None and np.isfinite(v) else "–"


def short_title(v):
    if v in PROFILE_TITLES:
        return PROFILE_TITLES[v]
    label, units, _ = var_meta(v)
    return f"{label} ({units})" if units else label


def empty_fig(msg="Choose an ITP to begin", height=None):
    fig = go.Figure()
    fig.add_annotation(text=msg, x=0.5, y=0.5, xref="paper", yref="paper", showarrow=False,
                       font=dict(size=14, color=MUTED))
    fig.update_layout(template=TEMPLATE, xaxis_visible=False, yaxis_visible=False,
                      margin=dict(l=20, r=20, t=20, b=20))
    return fig


def sel_shapes(d, sel, i0=0, i1=None):
    """Dotted lines at the selected profiles; only those inside the date window (so Reset axes
    autoranges to the window, not to an off-screen selection)."""
    i1 = len(d.time) if i1 is None else i1
    shapes = []
    for k, j in enumerate(sel or []):
        if i0 <= j < i1:
            shapes.append(dict(type="line", xref="x", yref="paper", x0=d.time[j], x1=d.time[j], y0=0, y1=1,
                               line=dict(color=PALETTE[k % len(PALETTE)], width=2, dash="dot")))
    return shapes


def window(d, win):
    """Profile index range [i0, i1) for the selected date window (whole record if none)."""
    n = len(d.time)
    if not win or win.get("itp") != d.itp:
        return 0, n
    tv = d.time.values
    i0 = int(np.searchsorted(tv, np.datetime64(pd.Timestamp(win["t0"])), side="left"))
    i1 = int(np.searchsorted(tv, np.datetime64(pd.Timestamp(win["t1"])), side="right"))
    i0 = min(max(i0, 0), max(n - 2, 0))
    i1 = min(max(i1, i0 + 2), n)
    return i0, i1


def nearest_profile(d, x):
    t = pd.Timestamp(x)
    return int(np.argmin(np.abs((d.time - t).total_seconds())))


# --------------------------------------------------------------------------- layout
def num(id_, value, step, label, tip=None):
    return html.Div([
        html.Label(label, htmlFor=id_, title=tip or ""),
        dcc.Input(id=id_, type="number", value=value, step=step, debounce=True, className="num"),
    ], className="field")


print("Fetching ITP catalog from WHOI (cached for 3 days)...")
CATALOG = io_itp.get_catalog()
print(f"{sum(k.startswith('itp') for k in CATALOG)} ITPs (Level 3) and "
      f"{sum(k.startswith('top') for k in CATALOG)} TOPs (Level 2) available.")


def catalog_options():
    cached = set(io_itp.cached_itps())
    opts = []
    for k in CATALOG:
        label = io_itp.pretty(k) + ("  · Level 2" if io_itp.level(k) == 2 else "") + ("  ✓ cached" if k in cached else "")
        opts.append({"label": label, "value": k, "search": io_itp.pretty(k)})
    return opts


sec_opts = [{"label": v[0], "value": k} for k, v in SECTION_VARS.items()]
ser_opts = [{"label": v[0], "value": k} for k, v in SERIES_VARS.items()]

app = Dash(__name__, title="ITP Viewer")
server = app.server

sidebar = html.Div(className="sidebar", children=[
    html.H1("ITP Viewer"),
    html.Div("WHOI ITPs (Level 3) and TOPs (Level 2) · 1-dbar", className="sub"),
    html.Label("Instrument", htmlFor="itp"),
    dcc.Dropdown(id="itp", options=catalog_options(), placeholder="Select an ITP or TOP…", clearable=False),
    dcc.Loading(html.Div(id="status", className="status"), type="dot"),

    html.H3("Sections"),
    html.Label("Top panel"), dcc.Dropdown(id="var-top", options=sec_opts, value="salt", clearable=False),
    html.Div([num("top-min", None, "any", "min"), num("top-max", None, "any", "max")], className="row2"),
    html.Label("Bottom panel"), dcc.Dropdown(id="var-bot", options=sec_opts, value="temp", clearable=False),
    html.Div([num("bot-min", None, "any", "min"), num("bot-max", None, "any", "max")], className="row2"),
    html.Div([num("mindepth", 0, 10, "Min depth (m)"), num("maxdepth", 400, 10, "Max depth (m)")], className="row2"),
    num("nlev", 30, 1, "Contour levels"),
    dcc.RadioItems(id="style", options=[{"label": " Filled contours (fast)", "value": "bands"},
                                        {"label": " Exact contours (slow)", "value": "contour"},
                                        {"label": " Pixels, continuous", "value": "heatmap"}],
                   value="bands", className="radio"),
    dcc.Checklist(id="overlays", options=[
        {"label": " Mixed-layer depth", "value": "mld"},
        {"label": " Isohaline depth", "value": "iso"},
        {"label": " Isopycnals (σθ)", "value": "isopyc"},
    ], value=["mld"], className="check"),

    html.H3("Mixed layer"),
    html.Div([num("dsig", 0.1, 0.01, "Δσ (kg/m³)", "Density threshold for MLD"),
              num("pref", 0, 1, "Ref. p (dbar)", "Reference pressure; 0 = shallowest good sample")],
             className="row2"),
    num("iso", 32.0, 0.1, "Isohaline S* for deepening potential",
        "Distance from MLD down to the S* isohaline (ignores Ekman pumping)"),

    html.H3("Other parameters"),
    html.Div([num("n2w", 5, 1, "N² smoothing (dbar)"), num("awp", 150, 10, "AW search below (dbar)")],
             className="row2"),
    html.Div([num("hct", 0, 5, "Heat top (dbar)"), num("hcb", 100, 5, "Heat bottom (dbar)")], className="row2"),

    html.H3("Export"),
    html.Button("Time series CSV", id="dl-ts-btn", className="btn"),
    html.Button("Selected profiles CSV", id="dl-pr-btn", className="btn"),
    dcc.Download(id="dl-ts"), dcc.Download(id="dl-pr"),
    html.Div(["Data: ", html.A("WHOI ITP program", href="https://www2.whoi.edu/site/itp/", target="_blank")],
             className="foot"),
])

GCFG = {"displaylogo": False, "responsive": True}
GSTYLE = {"height": "100%"}

main = html.Div(className="main", children=[
    html.Div(className="card datebar", children=[
        html.Span("Dates", className="dlabel"),
        dcc.DatePickerRange(id="dates", display_format="YYYY-MM-DD", minimum_nights=0, className="dpr",
                            start_date_placeholder_text="start", end_date_placeholder_text="end"),
        html.Div(dcc.RangeSlider(id="tslider", min=0, max=1, step=1, value=[0, 1], marks=None,
                                 allowCross=False, updatemode="mouseup", allow_direct_input=False), className="slider"),
        html.Button("All dates", id="dates-all", className="btn small"),
        html.Span(id="win-info", className="wininfo"),
    ]),
    html.Div(className="card sec", children=[
        html.Div("Click a section to show that profile · drag a box to zoom to those dates · "
                 "'All dates' to reset", className="hint"),
        dcc.Graph(id="sections", figure=empty_fig(), config=GCFG, style=GSTYLE, className="graph"),
    ]),
    html.Div(className="card prof", children=[
        html.Div(className="profile-bar", children=[
            dcc.Dropdown(id="prof-vars", multi=True, value=["temp", "salt", "sig0", "N2"],
                         options=[{"label": SECTION_VARS[k][0], "value": k} for k in PROFILE_VARS]),
            dcc.Checklist(id="hold", options=[{"label": " Hold to compare", "value": "hold"}],
                          value=[], className="check inline"),
            html.Button("Clear", id="clear", className="btn small"),
        ]),
        html.Div(id="prof-info", className="profinfo"),
        dcc.Graph(id="profiles", figure=empty_fig("Click a section, the map, the time series or the T–S "
                                                  "diagram to show a profile"),
                  config=GCFG, style=GSTYLE, className="graph"),
    ]),
    html.Div(className="card tser", children=[
        dcc.Dropdown(id="series", options=ser_opts, value=["MLD", "ML_S", "ML_deepening"], multi=True),
        dcc.Graph(id="timeseries", figure=empty_fig(), config=GCFG, style=GSTYLE, className="graph"),
    ]),
    html.Div(className="card tsd", children=[
        html.Div("T–S diagram", className="hint"),
        dcc.Graph(id="ts", figure=empty_fig(), config=GCFG, style=GSTYLE, className="graph"),
    ]),
    html.Div(className="card mapc", children=[
        dcc.Checklist(id="map-opts", options=[{"label": " Other cached instruments", "value": "others"}],
                      value=[], className="check inline"),
        dcc.Graph(id="map", figure=empty_fig(), style=GSTYLE, className="graph",
                  config={"displaylogo": False, "responsive": True, "scrollZoom": False,
                          "displayModeBar": False, "doubleClick": False}),
    ]),
])

app.layout = html.Div([
    dcc.Store(id="loaded"),
    dcc.Store(id="sel", data=[]),
    dcc.Store(id="win"),
    dcc.Store(id="sel-shapes"),
    dcc.Store(id="tok-sec"), dcc.Store(id="tok-map"), dcc.Store(id="tok-ser"), dcc.Store(id="tok-tsd"),
    sidebar, main,
], className="app")

PARAM_INPUTS = [Input("dsig", "value"), Input("pref", "value"), Input("iso", "value"), Input("n2w", "value"),
                Input("hct", "value"), Input("hcb", "value"), Input("awp", "value")]


def prm_tuple(vals):
    p = params_from(vals)
    return (p.dsig, p.p_ref, p.isohaline, p.n2_smooth, p.hc_top, p.hc_bot, p.aw_min_p)


# --------------------------------------------------------------------------- callbacks
@app.callback(Output("loaded", "data"), Output("status", "children"), Output("itp", "options"),
              Output("sel", "data", allow_duplicate=True),
              Output("prof-vars", "options"), Output("var-top", "options"), Output("var-bot", "options"),
              Input("itp", "value"), prevent_initial_call=True)
def load(itp):
    try:
        d = io_itp.load_itp(itp)
        base_for(d.itp)
    except Exception as e:  # noqa: BLE001
        return (None, html.Span(f"Could not load {io_itp.pretty(itp)}: {e}", className="warn"), catalog_options(),
                [], no_update, no_update, no_update)
    extra = [{"label": var_meta(k)[0], "value": k} for k in d.extras]
    status = [f"{io_itp.pretty(itp)}: {len(d.time)} profiles, {d.time[0]:%Y-%m-%d} → {d.time[-1]:%Y-%m-%d}, "
              f"{d.pres[-1]:.0f} dbar"]
    if io_itp.level(itp) == 2:
        q = d.qc
        status += [html.Br(), html.Span(
            f"Level 2 (preliminary, not WHOI-QC'd). Auto-QC kept {q.get('profiles_kept', '?')} of "
            f"{q.get('profiles_total', '?')} profiles and removed {100 * q.get('removed_fraction', 0):.0f}% of "
            f"samples.", className="warn")]
    popts = [{"label": SECTION_VARS[k][0], "value": k} for k in PROFILE_VARS] + extra
    return itp, status, catalog_options(), [0], popts, sec_opts + extra, sec_opts + extra


DAY = pd.Timedelta(days=1)


def month_marks(t0, ndays, max_marks=9):
    months = pd.date_range(t0 + DAY, t0 + ndays * DAY, freq="MS")
    if len(months) == 0:
        return {0: f"{t0:%Y-%m-%d}"}
    step = int(np.ceil(len(months) / max_marks))
    out = {}
    for m in months[::step]:
        label = f"{m:%b %Y}" if (m.month == 1 or m is months[0]) else f"{m:%b}"
        out[int((m - t0) / DAY)] = label
    return out


@app.callback(Output("win", "data"), Output("tslider", "min"), Output("tslider", "max"), Output("tslider", "marks"),
              Output("tslider", "value"), Output("dates", "start_date"), Output("dates", "end_date"),
              Output("dates", "min_date_allowed"), Output("dates", "max_date_allowed"), Output("win-info", "children"),
              Input("loaded", "data"), Input("tslider", "value"), Input("dates", "start_date"),
              Input("dates", "end_date"), Input("dates-all", "n_clicks"), Input("sections", "relayoutData"),
              State("win", "data"), prevent_initial_call=True)
def set_window(itp, sval, sdate, edate, _all, rel, win):
    if not itp:
        return (no_update,) * 10
    d = io_itp.load_itp(itp)
    t0 = d.time[0].normalize()
    ndays = int(np.ceil((d.time[-1] - t0) / DAY)) or 1
    # Several inputs can fire together (e.g. a new instrument loads while the section reports its first
    # "autosize" relayout). Loading or "All dates" must win, or the date bar is left empty.
    fired = set(ctx.triggered_prop_ids.values())
    trig = ("loaded" if "loaded" in fired else "dates-all" if "dates-all" in fired else ctx.triggered_id)
    if trig == "loaded" and win and win.get("itp") == itp:
        trig = "keep"  # same instrument re-announced: keep the current window
    a, b = 0, ndays
    if trig == "keep":
        a = int((pd.Timestamp(win["t0"]) - t0) / DAY)
        b = int((pd.Timestamp(win["t1"]) - t0) / DAY)
    elif trig == "tslider" and sval:
        a, b = sval
    elif trig == "dates":
        a = int((pd.Timestamp(sdate) - t0) / DAY) if sdate else 0
        b = int((pd.Timestamp(edate) - t0) / DAY) + 1 if edate else ndays
    elif trig == "sections":
        rel = rel or {}
        lo = next((v for k, v in rel.items() if re.fullmatch(r"xaxis\d*\.range\[0\]", k)), None)
        hi = next((v for k, v in rel.items() if re.fullmatch(r"xaxis\d*\.range\[1\]", k)), None)
        if lo is not None and hi is not None:
            a = int(np.floor((pd.Timestamp(lo) - t0) / DAY))
            b = int(np.ceil((pd.Timestamp(hi) - t0) / DAY))
        else:
            return (no_update,) * 10  # depth-only zoom or Reset axes / double-click: keep the date range
    a = int(np.clip(a, 0, ndays - 1))
    b = int(np.clip(b, a + 1, ndays))
    new = {"itp": itp, "t0": (t0 + a * DAY).isoformat(), "t1": (t0 + b * DAY).isoformat()}
    i0, i1 = window(d, new)
    info = f"{i1 - i0} of {len(d.time)} profiles · {b - a} days"
    return (new if new != win else no_update, 0, ndays, month_marks(t0, ndays), [a, b],
            f"{t0 + a * DAY:%Y-%m-%d}", f"{t0 + (b - 1) * DAY:%Y-%m-%d}",
            f"{t0:%Y-%m-%d}", f"{t0 + ndays * DAY:%Y-%m-%d}", info)


@lru_cache(maxsize=64)
def stepped_scale(name, n):
    n = max(int(n), 2)
    cols = pc.sample_colorscale(pc.get_colorscale(name), [(i + 0.5) / n for i in range(n)])
    out = []
    for i, c in enumerate(cols):
        out += [[i / n, c], [(i + 1) / n, c]]
    return out


def section_trace(t, y, z, key, style, nlev, lo, hi, row):
    label, units, cs = var_meta(key)
    a, b = robust_range(z, lo, hi)
    cb = dict(title=dict(text="N² (s⁻²)" if key == "N2" else short_title(key), side="right", font=dict(size=11)),
              len=0.42, y=0.77 if row == 1 else 0.23, thickness=12, nticks=7, tickfont=dict(size=10))
    hov = "%{x|%Y-%m-%d %H:%M}<br>%{y:.0f} m<br>%{z:.4g}<extra></extra>"
    if style == "heatmap":
        return go.Heatmap(x=t, y=y, z=z, colorscale=cs, zmin=a, zmax=b, colorbar=cb, hovertemplate=hov)
    nlev = int(nlev or 30)
    if style == "bands":
        # Looks like contourf (discrete colour bands, interpolated boundaries) but renders ~20x faster
        return go.Heatmap(x=t, y=y, z=z, colorscale=stepped_scale(cs, nlev), zmin=a, zmax=b, zsmooth="best",
                          colorbar=cb, hovertemplate=hov)
    return go.Contour(x=t, y=y, z=z, colorscale=cs, autocontour=False,
                      contours=dict(start=a, end=b, size=(b - a) / max(nlev, 2), coloring="fill"),
                      line=dict(width=0), connectgaps=False, colorbar=cb, hovertemplate=hov,
                      zmin=a, zmax=b)


@app.callback(Output("sections", "figure"), Output("tok-sec", "data"),
              Input("loaded", "data"), Input("var-top", "value"), Input("var-bot", "value"),
              Input("top-min", "value"), Input("top-max", "value"), Input("bot-min", "value"),
              Input("bot-max", "value"), Input("mindepth", "value"), Input("maxdepth", "value"), Input("nlev", "value"),
              Input("style", "value"), Input("overlays", "value"), Input("win", "data"), *PARAM_INPUTS,
              State("sel", "data"))
def sections(itp, vtop, vbot, tmin, tmax, bmin, bmax, mindepth, maxdepth, nlev, style, overlays, win, *rest):
    *pvals, sel = rest
    if not itp:
        return empty_fig(), None
    d = io_itp.load_itp(itp)
    i0, i1 = window(d, win)
    tw = d.time[i0:i1]
    pt = prm_tuple(pvals)
    mindepth, maxdepth = depth_range(mindepth, maxdepth, itp)
    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.08,
                        subplot_titles=(var_meta(vtop)[0], var_meta(vbot)[0]))
    ser = series_for(itp, pt)
    sig_t, sig_y, sig_z = (section_grid(itp, "sig0", pt[3], mindepth, maxdepth, i0, i1) if "isopyc" in overlays
                           else (None,) * 3)
    for row, (key, lo, hi) in enumerate([(vtop, tmin, tmax), (vbot, bmin, bmax)], start=1):
        t, y, z = section_grid(itp, key, pt[3], mindepth, maxdepth, i0, i1)
        fig.add_trace(section_trace(t, y, z, key, style, nlev, lo, hi, row), row=row, col=1)
        if "isopyc" in overlays:
            a, b = robust_range(sig_z, None, None)
            fig.add_trace(go.Contour(x=sig_t, y=sig_y, z=sig_z, showscale=False, hoverinfo="skip",
                                     contours=dict(coloring="none", showlabels=True, start=np.floor(a * 2) / 2,
                                                   end=b, size=0.5, labelfont=dict(size=9, color="#ffffff")),
                                     line=dict(color="rgba(255,255,255,0.6)", width=0.8)), row=row, col=1)
        if "mld" in overlays:
            fig.add_trace(go.Scatter(x=tw, y=ser["MLD"][i0:i1], mode="lines", name="MLD",
                                     line=dict(color="white", width=1.6), showlegend=False,
                                     hovertemplate="MLD %{y:.1f} m<extra></extra>"), row=row, col=1)
        if "iso" in overlays:
            fig.add_trace(go.Scatter(x=tw, y=ser["P_iso"][i0:i1], mode="lines", name=f"S = {pt[2]:g}",
                                     line=dict(color="#ff6bcb", width=1.4, dash="dash"), showlegend=False,
                                     hovertemplate=f"S={pt[2]:g} at " + "%{y:.1f} m<extra></extra>"),
                          row=row, col=1)
        fig.update_yaxes(title_text="Depth (m)", autorange=False, range=[maxdepth, mindepth], row=row, col=1)
    fig.update_annotations(font_size=12, yshift=-2)
    fig.update_layout(template=TEMPLATE, margin=dict(l=50, r=8, t=22, b=22), showlegend=False,
                      shapes=sel_shapes(d, sel, i0, i1), uirevision=f"{itp}-{mindepth}-{maxdepth}-{i0}-{i1}",
                      hovermode="closest", clickmode="event", dragmode="zoom")
    fig.update_xaxes(range=[tw[0], tw[-1]], ticklabeloverflow="hide past domain")
    return fig, itp


@app.callback(Output("sel-shapes", "data"), Input("sel", "data"), State("loaded", "data"),
              State("win", "data"), prevent_initial_call=True)
def sections_marks(sel, itp, win):
    if not itp:
        return no_update
    d = io_itp.load_itp(itp)
    shapes = sel_shapes(d, sel, *window(d, win))
    for sh in shapes:
        sh["x0"] = sh["x1"] = pd.Timestamp(sh["x0"]).isoformat()
    return shapes


# Plotly.relayout touches only the shapes layer, so the section images aren't redrawn
app.clientside_callback(
    """
    function(shapes) {
        const gd = document.querySelector('#sections .js-plotly-plot');
        if (gd && gd.data && gd.data.length && window.Plotly) { window.Plotly.relayout(gd, {shapes: shapes || []}); }
        return window.dash_clientside.no_update;
    }
    """,
    Output("sel-shapes", "id"), Input("sel-shapes", "data"), prevent_initial_call=True)


@app.callback(Output("sel", "data"),
              Input("sections", "clickData"), Input("map", "clickData"), Input("timeseries", "clickData"),
              Input("ts", "clickData"), Input("clear", "n_clicks"),
              State("sel", "data"), State("hold", "value"), State("loaded", "data"), prevent_initial_call=True)
def select(c_sec, c_map, c_ts, c_tsd, _clear, sel, hold, itp):
    if not itp:
        return no_update
    trig = ctx.triggered_id
    if trig == "clear":
        return []
    d = io_itp.load_itp(itp)
    click = {"sections": c_sec, "map": c_map, "timeseries": c_ts, "ts": c_tsd}[trig]
    if not click or not click.get("points"):
        return no_update
    pt = click["points"][0]
    cd = pt.get("customdata")
    if cd is not None:
        j = int(cd[0] if isinstance(cd, list) else cd)
    elif trig in ("sections", "timeseries") and "x" in pt:
        j = nearest_profile(d, pt["x"])
    else:
        return no_update
    sel = list(sel or [])
    if "hold" in (hold or []):
        if j in sel:
            sel.remove(j)
        else:
            sel = (sel + [j])[-MAX_HELD:]
    else:
        sel = [j]
    return sel


def map_scale(lat, lon):
    """Zoom for the polar stereographic map so the whole track fits (empirical: scale 8 ~ 7 deg extent)."""
    if lat.size < 2:
        return 2.0
    clat = np.radians(np.mean(lat))
    dlon = np.degrees(np.ptp(np.unwrap(np.radians(lon)))) * np.cos(clat)
    extent = max(np.ptp(lat), dlon)
    return float(np.clip(55 / (extent + 1), 1, 40))


@lru_cache(maxsize=4)
def others_track(itp, cached):
    lon, lat = [], []
    for n in cached:
        if n == itp:
            continue
        try:
            o = io_itp.load_itp(n)
        except Exception:  # noqa: BLE001
            continue
        lon += [float(v) for v in o.lon] + [None]
        lat += [float(v) for v in o.lat] + [None]
    return lon, lat


def star_data(d, sel):
    sel = [j for j in (sel or []) if j < len(d.time)]
    return dict(lon=[float(d.lon[j]) for j in sel], lat=[float(d.lat[j]) for j in sel],
                color=[PALETTE[k % len(PALETTE)] for k in range(len(sel))])


@app.callback(Output("map", "figure"), Output("tok-map", "data"), Input("loaded", "data"), Input("map-opts", "value"), Input("win", "data"),
              State("sel", "data"))
def map_fig(itp, opts, win, sel):
    if not itp:
        return empty_fig(), None
    d = io_itp.load_itp(itp)
    i0, i1 = window(d, win)
    fig = go.Figure()
    lon, lat = others_track(itp, tuple(io_itp.cached_itps())) if "others" in (opts or []) else ([], [])
    fig.add_trace(go.Scattergeo(lon=lon, lat=lat, mode="lines", line=dict(color="#56606c", width=1),
                                hoverinfo="skip", showlegend=False))
    fig.add_trace(go.Scattergeo(lon=d.lon, lat=d.lat, mode="lines", line=dict(color="rgba(200,210,220,0.3)", width=1),
                                hoverinfo="skip", showlegend=False))
    days = (d.time - d.time[0]).total_seconds() / 86400
    idx = np.arange(i0, i1)
    fig.add_trace(go.Scattergeo(
        lon=d.lon[i0:i1], lat=d.lat[i0:i1], mode="markers", customdata=idx,
        marker=dict(size=4, color=days[i0:i1], colorscale="Viridis", cmin=0, cmax=float(days[-1]),
                    colorbar=dict(title=dict(text="days", side="right"), thickness=8, len=0.8, x=1.0)),
        text=[f"{t:%Y-%m-%d %H:%M}" for t in d.time[i0:i1]],
        hovertemplate="Profile %{customdata}<br>%{text}<br>%{lat:.3f}°N %{lon:.3f}°E<extra></extra>",
        showlegend=False))
    sd = star_data(d, sel)
    fig.add_trace(go.Scattergeo(lon=sd["lon"], lat=sd["lat"], mode="markers", showlegend=False, hoverinfo="skip",
                                marker=dict(size=14, symbol="star", color=sd["color"],
                                            line=dict(color="white", width=1))))
    lat_ok = d.lat[np.isfinite(d.lat)]
    lon_ok = d.lon[np.isfinite(d.lon)]
    clon = float(np.degrees(np.angle(np.mean(np.exp(1j * np.radians(lon_ok)))))) if lon_ok.size else 0
    fig.update_geos(projection_type="stereographic", projection_rotation=dict(lat=90, lon=clon),
                    center=dict(lat=float(np.mean(lat_ok)) if lat_ok.size else 85, lon=clon),
                    projection_scale=map_scale(lat_ok, lon_ok),
                    showland=True, landcolor="#2b3038", showocean=True, oceancolor="#0e1a26", bgcolor=BG,
                    showcoastlines=True, coastlinecolor="#6e7681", lataxis_showgrid=True, lonaxis_showgrid=True,
                    lataxis_gridcolor="#2a3a4a", lonaxis_gridcolor="#2a3a4a", showframe=False,
                    lataxis_dtick=5, lonaxis_dtick=30, resolution=50)
    fig.update_layout(template=TEMPLATE, margin=dict(l=0, r=0, t=0, b=0), dragmode=False,
                      uirevision=str(itp) + str(opts))
    return fig, itp


@app.callback(Output("map", "figure", allow_duplicate=True), Input("sel", "data"), State("loaded", "data"),
              State("tok-map", "data"), prevent_initial_call=True)
def map_marks(sel, itp, tok):
    if not itp or tok != itp:
        return no_update
    sd = star_data(io_itp.load_itp(itp), sel)
    p = Patch()
    p["data"][3]["lon"] = sd["lon"]
    p["data"][3]["lat"] = sd["lat"]
    p["data"][3]["marker"]["color"] = sd["color"]
    return p


def ts_sel_points(d, vals, sel):
    sel = [j for j in (sel or []) if j < len(d.time)]
    return dict(x=[d.time[j] for j in sel], y=[float(vals[j]) for j in sel],
                color=[PALETTE[c % len(PALETTE)] for c in range(len(sel))])


@app.callback(Output("timeseries", "figure"), Output("tok-ser", "data"), Input("loaded", "data"), Input("series", "value"),
              Input("win", "data"), *PARAM_INPUTS, State("sel", "data"))
def timeseries(itp, keys, win, *rest):
    *pvals, sel = rest
    if not itp or not keys:
        return empty_fig("Pick quantities to plot"), None
    d = io_itp.load_itp(itp)
    i0, i1 = window(d, win)
    pt = prm_tuple(pvals)
    ser = series_for(itp, pt)
    n = len(keys)
    fig = make_subplots(rows=n, cols=1, shared_xaxes=True, vertical_spacing=0.045)
    for i, k in enumerate(keys, start=1):
        label, units, rev = SERIES_VARS[k]
        if k == "P_iso":
            label = f"Depth of S = {pt[2]:g}"
        if k == "HC":
            label = f"Heat content {pt[4]:g}–{pt[5]:g} dbar"
        if k == "ML_deepening":
            ib = baseline_index(ser, k, i0, i1)
            ref = f"{d.time[ib]:%Y-%m-%d %H:%M}" if ib is not None else "n/a"
            label = f"Δ ML deepening potential to S = {pt[2]:g} (rel. to {ref})"
        vals = series_values(ser, k, i0, i1)
        fig.add_trace(go.Scattergl(x=d.time[i0:i1], y=vals[i0:i1], mode="lines+markers", marker=dict(size=3),
                                 line=dict(width=1.2, color=LINE), name=label, showlegend=False,
                                 hovertemplate=f"{label}: " + "%{y:.4g} " + units + "<br>%{x|%Y-%m-%d %H:%M}"
                                               "<extra></extra>"),
                      row=i, col=1)
        sp = ts_sel_points(d, vals, sel)
        fig.add_trace(go.Scatter(x=sp["x"], y=sp["y"], mode="markers", showlegend=False, hoverinfo="skip",
                                 marker=dict(size=9, color=sp["color"], line=dict(color="white", width=1))),
                      row=i, col=1)
        # Label inside the panel (top-left) instead of a rotated axis title that collides with its neighbours
        yref = "y domain" if i == 1 else f"y{i} domain"
        fig.add_annotation(text=f"{label} ({units})" if units else label, xref="x domain", yref=yref,
                           x=0.005, y=1.0, xanchor="left", yanchor="top", showarrow=False,
                           font=dict(size=10, color=TEXT), bgcolor="rgba(22,27,34,0.75)", borderpad=1)
        fig.update_yaxes(autorange="reversed" if rev else True, nticks={1: 6, 2: 5, 3: 4, 4: 3}.get(n, 2),
                         tickfont_size=10, row=i, col=1)
    fig.update_layout(template=TEMPLATE, margin=dict(l=42, r=8, t=4, b=22),
                      hovermode="closest", uirevision=f"{itp}-{i0}-{i1}")
    fig.update_xaxes(range=[d.time[i0], d.time[i1 - 1]], ticklabeloverflow="hide past domain")
    return fig, [itp, keys]


@app.callback(Output("timeseries", "figure", allow_duplicate=True), Input("sel", "data"),
              State("loaded", "data"), State("series", "value"), State("tok-ser", "data"), State("win", "data"),
              *[State(i.component_id, "value") for i in PARAM_INPUTS], prevent_initial_call=True)
def timeseries_marks(sel, itp, keys, tok, win, *pvals):
    if not itp or not keys or tok != [itp, keys]:
        return no_update
    d = io_itp.load_itp(itp)
    i0, i1 = window(d, win)
    ser = series_for(itp, prm_tuple(pvals))
    p = Patch()
    for i, k in enumerate(keys):
        sp = ts_sel_points(d, series_values(ser, k, i0, i1), sel)
        p["data"][2 * i + 1]["x"] = sp["x"]
        p["data"][2 * i + 1]["y"] = sp["y"]
        p["data"][2 * i + 1]["marker"]["color"] = sp["color"]
    return p


@lru_cache(maxsize=12)
def ts_background(itp, i0, i1):
    d = io_itp.load_itp(itp)
    st = max(1, int(np.ceil((i1 - i0) / 200)))
    S = d.salt[::4, i0:i1:st]
    T = d.temp[::4, i0:i1:st]
    J = np.broadcast_to(np.arange(i0, i1, st)[None, :], S.shape)
    ok = np.isfinite(S) & np.isfinite(T)
    return S[ok].astype(np.float32), T[ok].astype(np.float32), J[ok].astype(np.int32)


def ts_lines(d, sel):
    sel = [j for j in (sel or []) if j < len(d.time)][:MAX_HELD]
    out = []
    for k in range(MAX_HELD):
        if k < len(sel):
            j = sel[k]
            out.append((d.salt[::2, j].astype(np.float32), d.temp[::2, j].astype(np.float32), j))
        else:
            out.append(([], [], -1))
    return out


@app.callback(Output("ts", "figure"), Output("tok-tsd", "data"), Input("loaded", "data"), Input("win", "data"), State("sel", "data"))
def ts_fig(itp, win, sel):
    if not itp:
        return empty_fig(), None
    d = io_itp.load_itp(itp)
    i0, i1 = window(d, win)
    S, T, J = ts_background(itp, i0, i1)
    fig = go.Figure()
    s_lo, s_hi = np.percentile(S, [0.5, 99.9])
    t_lo, t_hi = np.percentile(T, [0.1, 99.9])
    sg = np.linspace(s_lo - 0.2, s_hi + 0.2, 120)
    tg = np.linspace(t_lo - 0.2, t_hi + 0.2, 120)
    SS, TT = np.meshgrid(sg, tg)
    sig = dv.gsw.sigma0(SS * 35.16504 / 35, TT)
    fig.add_trace(go.Contour(x=sg, y=tg, z=sig, showscale=False, hoverinfo="skip",
                             contours=dict(coloring="none", showlabels=True, labelfont=dict(size=9, color=MUTED)),
                             line=dict(color="#39424e", width=0.8), ncontours=12, showlegend=False))
    fig.add_trace(go.Scattergl(x=S, y=T, mode="markers", customdata=J, showlegend=False,
                               marker=dict(size=2, color="#7d8590", opacity=0.35),
                               hovertemplate="Profile %{customdata}<br>S %{x:.3f}, T %{y:.3f}<extra></extra>"))
    for k, (x, y, j) in enumerate(ts_lines(d, sel)):
        fig.add_trace(go.Scatter(x=x, y=y, mode="lines", showlegend=False, customdata=[j] * len(x),
                                 line=dict(color=PALETTE[k % len(PALETTE)], width=2),
                                 hovertemplate="Profile %{customdata}<br>S %{x:.3f}, T %{y:.3f}<extra></extra>"))
    fig.update_layout(template=TEMPLATE, margin=dict(l=45, r=5, t=5, b=35),
                      xaxis_title="Practical salinity", yaxis_title="Temperature (°C)",
                      uirevision=f"{itp}-{i0}-{i1}",
                      xaxis_range=[s_lo - 0.1, s_hi + 0.1], yaxis_range=[t_lo - 0.1, t_hi + 0.1])
    return fig, itp


@app.callback(Output("ts", "figure", allow_duplicate=True), Input("sel", "data"), State("loaded", "data"),
              State("tok-tsd", "data"), prevent_initial_call=True)
def ts_marks(sel, itp, tok):
    if not itp or tok != itp:
        return no_update
    p = Patch()
    for k, (x, y, j) in enumerate(ts_lines(io_itp.load_itp(itp), sel)):
        p["data"][2 + k]["x"] = x
        p["data"][2 + k]["y"] = y
        p["data"][2 + k]["customdata"] = [j] * len(x)
    return p


@app.callback(Output("profiles", "figure"), Output("prof-info", "children"),
              Input("sel", "data"), Input("prof-vars", "value"),
              Input("mindepth", "value"), Input("maxdepth", "value"), Input("loaded", "data"), *PARAM_INPUTS)
def profiles(sel, pvars, pmin, pmax, itp, *pvals):
    if not itp or not sel or not pvars:
        return empty_fig("Click a section, the map, the time series or the T–S diagram to show a vertical "
                         "profile"), ""
    d = io_itp.load_itp(itp)
    pt = prm_tuple(pvals)
    ser = series_for(itp, pt)
    depth = base_for(itp)["depth"]
    ymin, ymax = depth_range(pmin, pmax, itp)
    vis = (depth >= ymin) & (depth <= ymax)
    fig = make_subplots(rows=1, cols=len(pvars), shared_yaxes=True, horizontal_spacing=0.035,
                        subplot_titles=[short_title(v) for v in pvars])
    for c, v in enumerate(pvars, start=1):
        Z = field(itp, v, pt[3])
        if v == "N2":
            Z = Z * 1e4  # plotted in 10^-4 s^-2 so tick labels stay short
        for k, j in enumerate(sel):
            col = PALETTE[k % len(PALETTE)]
            name = f"#{d.profile_id[j]} {d.time[j]:%Y-%m-%d %H:%M}"
            fig.add_trace(go.Scatter(x=Z[vis, j], y=depth[vis], mode="lines", line=dict(color=col, width=1.6),
                                     name=name, legendgroup=str(j), showlegend=(c == 1 and len(sel) > 1),
                                     hovertemplate="%{x:.4g} at %{y:.0f} m<extra>" + f"#{d.profile_id[j]}"
                                                   "</extra>"), row=1, col=c)
            mld = ser["MLD"][j]
            if np.isfinite(mld):
                fig.add_hline(y=mld, line=dict(color=col, width=1, dash="dash"), row=1, col=c)
        fig.update_xaxes(nticks=4 if len(pvars) <= 4 else 3, tickfont_size=10, row=1, col=c)
    fig.update_yaxes(range=[ymax, ymin], autorange=False)
    fig.update_yaxes(title_text="Depth (m)", row=1, col=1)
    j = sel[-1]
    info = [html.B(f"#{d.profile_id[j]}"), f" · {d.time[j]:%Y-%m-%d %H:%M} · {d.lat[j]:.2f}°N {d.lon[j]:.2f}°E",
            html.Br(),
            f"MLD {fmt(ser['MLD'][j], '.1f', ' m')} · ML S {fmt(ser['ML_S'][j], '.3f')} · "
            f"ML T {fmt(ser['ML_T'][j], '.3f', ' °C')} · deepening potential to S={pt[2]:g}: "
            f"{fmt(ser['ML_deepening_abs'][j], '.1f', ' m')} · dashed lines = MLD"]
    if not np.isfinite(ser["MLD"][j]):
        info.append(html.Span(" (profile doesn't reach the surface layer)", className="warn"))
    fig.update_layout(template=TEMPLATE, margin=dict(l=48, r=10, t=22, b=24 + 18 * (len(sel) > 1)),
                      legend=dict(orientation="h", y=-0.05, yanchor="top", font=dict(size=10)))
    fig.update_annotations(font_size=11)
    return fig, info


@app.callback(Output("dl-ts", "data"), Input("dl-ts-btn", "n_clicks"), State("loaded", "data"), State("win", "data"),
              *[State(i.component_id, "value") for i in PARAM_INPUTS], prevent_initial_call=True)
def dl_ts(_n, itp, win, *pvals):
    """Exports the active date range; relative series use the same baseline as the plot."""
    if not itp:
        return no_update
    d = io_itp.load_itp(itp)
    i0, i1 = window(d, win)
    ser = series_for(itp, prm_tuple(pvals))
    sl = slice(i0, i1)
    df = pd.DataFrame({"time": d.time[sl], "profile": d.profile_id[sl], "lat": d.lat[sl], "lon": d.lon[sl]})
    for k, (label, units, _) in SERIES_VARS.items():
        col = f"{k} ({units})" if units else k
        df[col.replace("ML_deepening (", "ML_deepening_change_from_window_start (")] = series_values(ser, k, i0, i1)[sl]
    return dcc.send_data_frame(df.to_csv, f"{itp}_timeseries_{d.time[i0]:%Y%m%d}-{d.time[i1 - 1]:%Y%m%d}.csv",
                               index=False)


@app.callback(Output("dl-pr", "data"), Input("dl-pr-btn", "n_clicks"), State("loaded", "data"),
              State("sel", "data"), State("n2w", "value"), prevent_initial_call=True)
def dl_pr(_n, itp, sel, n2w):
    if not itp or not sel:
        return no_update
    d = io_itp.load_itp(itp)
    w = int(n2w or 5)
    rows = []
    for j in sel:
        df = pd.DataFrame({"profile": d.profile_id[j], "time": d.time[j], "lat": d.lat[j], "lon": d.lon[j],
                           "pressure_dbar": d.pres, "depth_m": base_for(itp)["depth"]})
        for v in PROFILE_VARS + list(d.extras):
            df[v] = field(itp, v, w)[:, j]
        rows.append(df.dropna(subset=["temp", "salt"], how="all"))
    out = pd.concat(rows)
    return dcc.send_data_frame(out.to_csv, f"{itp}_profiles.csv", index=False)


if __name__ == "__main__":
    app.run(debug=False, port=8050)
