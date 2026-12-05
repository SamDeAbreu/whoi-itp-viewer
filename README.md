<div align="center">

<img src="icon/itp_viewer_256.png" width="128" alt="ITP Viewer icon: an ice floe with a tethered profiler above colour-banded ocean layers">

# ITP Viewer

**An Ocean Data View–style explorer for WHOI Ice-Tethered Profiler (ITP) and Tethered Ocean Profiler (TOP) data.**
Time–depth sections, clickable profiles, T–S diagrams, track maps and mixed-layer diagnostics for every WHOI ITP and TOP,
in one dark-themed window.

[![Latest release](https://img.shields.io/github/v/release/SamDeAbreu/whoi-itp-viewer?label=release&color=58a6ff)](https://github.com/SamDeAbreu/whoi-itp-viewer/releases/latest)
[![Build desktop app](https://github.com/SamDeAbreu/whoi-itp-viewer/actions/workflows/build-desktop.yml/badge.svg)](https://github.com/SamDeAbreu/whoi-itp-viewer/actions/workflows/build-desktop.yml)
![Platform](https://img.shields.io/badge/desktop-Windows-0078d4)
![Python](https://img.shields.io/badge/python-3.11%2B-3776ab)
[![License: MIT](https://img.shields.io/badge/license-MIT-3fb950)](LICENSE)

### [⬇ Download for Windows](https://github.com/SamDeAbreu/whoi-itp-viewer/releases/latest/download/ITP-Viewer-windows.zip)

<sub>No Python needed · ~64 MB zip · or run it from source on any OS, see below</sub>

<br>

<img src="docs/screenshot.png" alt="ITP Viewer showing ITP 120: salinity and temperature sections with the mixed-layer depth, two held profiles, mixed-layer time series, a T–S diagram and the drift track on a polar map" width="100%">

</div>

## Highlights

- **Every WHOI instrument in one list.** 111 ITPs (Level 3, final) and 28 TOPs (Level 2), found automatically on WHOI's
  data server, downloaded on first use and cached locally.
- **Time–depth sections** of salinity, temperature, SA, Θ, σθ, T − T<sub>freezing</sub>, N² and extra sensors such as
  dissolved oxygen, drawn like contourf. Overlays show the mixed-layer depth, an isohaline and isopycnals.
- **Click anywhere** on a section, the map, a time series or the T–S diagram to see that vertical profile. Hold up
  to 8 profiles to compare them.
- **Mixed-layer diagnostics:** MLD with a density threshold you can set, mixed-layer S/T/σθ, isohaline depth,
  **mixed-layer deepening potential** (shown relative to the start of the selected dates), heat content, halocline
  N² maximum and the Atlantic Water core.
- **Date range** with a slider, date pickers, or by dragging a box on a section. Every panel follows it.
- **CSV export** of the time series and the selected profiles. Everything is computed with TEOS-10 (`gsw`).

## Get started

### Desktop app (Windows)

1. Download **[ITP-Viewer-windows.zip](https://github.com/SamDeAbreu/whoi-itp-viewer/releases/latest/download/ITP-Viewer-windows.zip)**
   from the [latest release](https://github.com/SamDeAbreu/whoi-itp-viewer/releases/latest) and unzip it.
2. Run **`ITP Viewer.exe`**. The app isn't code-signed, so the first time Windows may say *"Windows protected your
   PC"*. Choose **More info → Run anyway**.
3. Pick an ITP or TOP from the list. The first start fetches the instrument list from WHOI (~15 s); after that it is
   cached.

The app runs entirely on your computer on a private local port, and closing the window quits it. Downloaded data are
cached in `~/.itp_viewer`.

### From source (Windows, macOS, Linux)

```bash
pip install -r requirements.txt
python app.py                 # opens in your browser at http://127.0.0.1:8050
```

For the native window, also install `requirements-desktop.txt` and run `python desktop.py`.

## Using it

| Panel | What it shows |
|---|---|
| **Sections** (top left) | Two time–depth panels; choose the variable, colour range, contour levels and depth range in the sidebar. Click to show a profile, drag a box to zoom to those dates. |
| **Profiles** (top right) | T, S, σθ, N², Θ, SA, T − T<sub>f</sub> against depth. Dashed lines mark each profile's MLD; the header lists its MLD, mixed-layer S/T and deepening potential. |
| **Time series** (bottom left) | Any of the derived quantities listed under [Definitions](#definitions), for the selected dates. |
| **T–S diagram** | All profiles in grey on σθ contours, with the selected profiles in colour. |
| **Map** | Polar stereographic drift track coloured by days since deployment; optionally the tracks of other downloaded instruments. |

**Date range** (bar at the top): type or pick dates, drag the slider, or drag a box on a section. **All dates** resets
it. *Reset axes* and double-click only undo zooming. Sections are re-gridded for the window, so zooming in shows full
detail.

<details>
<summary><b>TOPs and Level 2 data quality</b></summary>

WHOI publishes **no Level 3 (final) product for TOPs**. The app uses `topNNgrddata.zip`, the Level 2 real-time, 1-dbar
product. It is preliminary and has not been quality-controlled by WHOI. TOPs are labelled "Level 2" in the list, and the
status line says how much data the automatic QC kept. The automatic QC is applied to TOPs only:

- temperature outside −2.5…6 °C is treated as missing (fill values such as 999.9 and failed sensors stuck at −5.98 °C)
- salinity is dropped wherever temperature is bad, because it is computed from it, and outside 15…36
- single-point spikes are removed (> 0.5 °C or > 0.3 psu from a 5-dbar running median)
- a profile is rejected if more than 25 % of its samples fail, or if fewer than 10 good samples remain
- an instrument with fewer than 20 usable profiles is reported as having no usable data (currently TOP 1)

Many TOP files are dominated by 1–6-sample casts, so the kept/total profile counts can look low (e.g. TOP 16 keeps 252 of
2877); those casts have no depth structure to show. Plots are capped at the deepest data, which is about 200 m for most
TOPs and about 790 m for TOP 28.
</details>

<details>
<summary><b id="definitions">Definitions</b></summary>

All quantities use TEOS-10 (`gsw`).

- **MLD**: the depth where σθ first exceeds σθ(p_ref) + Δσ, linearly interpolated between levels. The defaults are
  Δσ = 0.1 kg m⁻³ and p_ref = the shallowest good sample (ITPs usually start at 5–7 dbar). Profiles whose shallowest
  good sample is more than 15 dbar below p_ref get no MLD.
- **Mixed-layer S, T, σθ**: means from the top of the profile down to the MLD.
- **Isohaline depth**: the first depth below the MLD where S ≥ S* (default 32; set it to suit the basin).
- **ML deepening potential** = isohaline depth − MLD, ignoring Ekman pumping. It is undefined when the mixed layer is
  already saltier than S*. The time series shows **Δ ML deepening potential**: the change since the first valid value in
  the selected date range, so it starts at 0. The absolute value is available as its own series and in the profile
  header. The time series CSV covers the selected dates with the same baseline.
- **N²**: `gsw.Nsquared` on 1-dbar levels, then a NaN-aware running mean (window set in the sidebar). Profiles plot it
  in 10⁻⁴ s⁻².
- **Heat content**: ∫ c<sub>p0</sub> (Θ − Θ<sub>f</sub>) dp / g between the two pressures you set, in MJ m⁻². The
  shallowest good value is extended up to the top of the layer when the gap is under 15 dbar. Profiles missing more
  than 10 % of the layer get no value.
- **Atlantic Water core**: the maximum Θ below the search pressure (default 150 dbar). It is discarded if the maximum
  sits at the bottom of the profile, because then the core wasn't resolved.
- **Depth**: from pressure with `gsw.z_from_p` at the instrument's mean latitude. Parameters entered in dbar are within
  about 1 % of metres.
</details>

<details>
<summary><b>Where the data come from</b></summary>

- **Instrument list:** WHOI's public data server, `https://scienceweb.whoi.edu/itp/data/`. Each `itpsysNN/` or
  `topsysNN/` folder's `MD5SUMS` file says whether the needed product exists. The list is cached for 3 days.
- **ITPs:** `itpNNfinal.zip` (Level 3, 1-dbar `grd` files).
- **TOPs:** `topNNgrddata.zip` (Level 2).
- **Caching:** each instrument is downloaded once, gridded and saved to `~/.itp_viewer/<instrument>.npz`, together with
  its TEOS-10 fields. Delete that folder to re-download.

**Please cite the data as WHOI requests:** the Ice-Tethered Profiler data were collected and made available by the
Ice-Tethered Profiler Program (Toole et al., 2011; Krishfield et al., 2008) based at the Woods Hole Oceanographic
Institution ([whoi.edu/itp](https://www2.whoi.edu/site/itp/)). Archived at NOAA NCEI:
[doi:10.7289/v5mw2f7x](https://doi.org/10.7289/v5mw2f7x).
</details>

<details>
<summary><b>Desktop app details, building and troubleshooting</b></summary>

- **How it works:** `desktop.py` serves the same Dash app on a private localhost port (waitress) and shows it in a
  native window (pywebview, using Microsoft WebView2 on Windows), with a loading screen while the instrument list
  loads. CSV downloads and the WHOI link work as in a browser.
- **Builds:** every push builds `ITP Viewer.exe` on GitHub's Windows machines
  ([workflow](.github/workflows/build-desktop.yml)) and runs a self-test on it, including a simulated downloaded zip.
  Tags `v*` publish the zip as a release.
- **Build it yourself:** `pip install -r requirements.txt -r requirements-desktop.txt`, then `python build_exe.py`.
  The output is `dist/ITP Viewer/`, about 165 MB.
- **Self-test:** `python desktop.py --self-test` (or `"ITP Viewer.exe" --self-test`) checks the window backend, the
  server, the bundled assets, TEOS-10 and HTTPS without opening a window.
- **If the app doesn't start:** the reason is in `~/.itp_viewer/desktop.log`.
- **"Failed to resolve Python.Runtime.Loader.Initialize" (builds before v1.0.0):** Windows is blocking the unzipped
  files because they were downloaded. Current builds unblock their own files. For an old copy, run
  `Get-ChildItem -Recurse "<unzipped folder>" | Unblock-File` in PowerShell.
- **Icon:** drawn by [`tools/make_icon.py`](tools/make_icon.py). The README screenshot is taken in the cloud by
  [`tools/screenshot.py`](tools/screenshot.py).
</details>

## Project layout

| File | Purpose |
|---|---|
| `app.py` | Dash layout and callbacks (the whole interface) |
| `itp_data.py` | Instrument list, download, parsing, gridding, Level 2 QC and caching |
| `derived.py` | TEOS-10, N², mixed layer, heat content and Atlantic Water calculations |
| `desktop.py` | Native-window launcher and `--self-test` |
| `build_exe.py` | PyInstaller build of the Windows app |
| `assets/` | Dark theme stylesheet and favicon |
| `icon/`, `tools/` | App icon and the scripts that make the icon and screenshot |

## License

The code is released under the [MIT License](LICENSE). The ITP and TOP data are not included in this repository: they
are downloaded from WHOI on first use and remain subject to WHOI's citation and acknowledgement requests.
