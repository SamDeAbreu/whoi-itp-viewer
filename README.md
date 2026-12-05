# ITP Viewer

A dark-themed browser app, similar to Ocean Data View, for WHOI Ice-Tethered Profiler (ITP) **Level 3** data (final,
1-dbar binned) and Tethered Ocean Profiler (TOP) **Level 2** data.

## Run

```
pip install -r requirements.txt
python app.py
```

Then open http://127.0.0.1:8050 (on Windows you can also double-click `run_ITP_viewer.bat`).

On first start the app scans `https://scienceweb.whoi.edu/itp/data/` to find every ITP that has an
`itpNNfinal.zip`. This takes about 15 s and the result is cached for 3 days. The first time you select an
ITP, its data are downloaded once (a few MB, 5–25 s) and cached in `~/.itp_viewer/itpNN.npz`. After that it
loads instantly. To refresh, delete that folder.

## Desktop app

The viewer can also run as a normal desktop app in its own window, with no browser tab or address bar.

- **Download (Windows, no Python needed):** each push to GitHub builds `ITP Viewer.exe` on GitHub's Windows machines.
  Open the repo's **Actions** tab, pick the latest "Build desktop app" run and download **ITP-Viewer-windows** from
  its Artifacts section. Tagged versions (`v1.0.0`, …) are also attached to the **Releases** page. Unzip it and run
  `ITP Viewer.exe`. The app isn't code-signed, so the first time Windows may say "Windows protected your PC". Choose
  **More info → Run anyway**.
- **From source:** `pip install -r requirements.txt -r requirements-desktop.txt`, then `python desktop.py`.
- **Build the .exe yourself:** `python build_exe.py`. The output is `dist/ITP Viewer/`, about 165 MB (about 60 MB zipped).

The window first shows a loading screen while it fetches the instrument list. The app runs on a private local port
and quits when you close the window. CSV downloads and the WHOI link work as in the browser. If it fails to start,
the details are in `~/.itp_viewer/desktop.log`. `python desktop.py --self-test` checks the whole stack without
opening a window; CI runs it on the packaged `.exe`.

If an older build fails with *"Failed to resolve Python.Runtime.Loader.Initialize"*, Windows is blocking the
unzipped files because they were downloaded. Current builds unblock their own files on start. For an old copy, run
`Get-ChildItem -Recurse "<unzipped folder>" | Unblock-File` in PowerShell, or unblock the zip before extracting it
(right-click → Properties → **Unblock**).

## What's on screen

Everything fits on one screen with no page scrolling. The top row has the sections with the profiles beside them.
The bottom row has the time series, the T–S diagram and a small fixed map. **Min/Max depth** in the sidebar sets
the depth range of both the sections and the profiles.

**Date range** (bar at the top): there are three ways to set it. You can type dates or pick them, drag the slider ends,
or **drag a box across a section**. Press **All dates** to see the whole deployment again. Reset axes and double-click
only reset the zoom, not the dates. The
sections, time series, T–S diagram and map all follow the window. Sections are re-gridded for the window, so zooming in
shows full detail.

**Speed notes**: "Filled contours (fast)" draws banded colours with a smoothed heatmap and a stepped colour scale.
It looks like contourf and draws about 8× faster than Plotly's contour trace. That trace is still available as
"Exact contours (slow)". Sections are sent at about panel resolution (≤600 × 220 cells, float32), and grids are
cached. Clicking a profile only moves the markers on the other plots; nothing is recomputed. The TEOS-10 fields are
saved to `~/.itp_viewer/itpNN_derived_v1.npz` the first time, so restarting the app is quick.

| Panel | Content |
|---|---|
| **Sections** | Time vs. depth filled contours (or faster pixel plots) for any two variables: practical S, in-situ T, SA, Θ, σθ, T − T_f, N², log₁₀N², plus extra sensors such as dissolved oxygen when an ITP has them. Overlays: MLD, isohaline depth, σθ isopycnals. Click anywhere to show that profile. Zooming in time also zooms the time series. |
| **Map** | Polar stereographic track, coloured by days since deployment. Click a point to show that profile. You can also show the tracks of other ITPs you've already downloaded. |
| **Time series** | MLD, mixed-layer S / T / T−T_f / σθ, isohaline depth, **ML deepening potential**, heat content, max N² and its depth, Atlantic Water core Θ and depth. |
| **T–S diagram** | All profiles in grey with σθ contours, and the selected profiles in colour. Click a point to select its profile. |
| **Profiles** | T, S, σθ, N², Θ, SA and T−T_f against depth. Tick "Hold profiles" to overlay up to 8 profiles. Dashed lines mark each profile's MLD. |

Export: the time series CSV has every derived quantity for every profile; the selected profiles CSV has the full profiles.

## TOPs (Tethered Ocean Profilers)

WHOI publishes **no Level 3 (final) product for TOPs**. The app uses `topNNgrddata.zip`, the Level 2 real-time,
1-dbar product. It is preliminary and has not been quality-controlled by WHOI. TOPs are labelled "Level 2" in the
dropdown, and the status line says how much data the automatic QC kept. The automatic QC is applied to TOPs only:

- temperature outside −2.5…6 °C is treated as missing (fill values such as 999.9 and failed sensors stuck at −5.98 °C)
- salinity is dropped wherever temperature is bad, because it is computed from it, and outside 15…36
- single-point spikes are removed (> 0.5 °C or > 0.3 psu from a 5-dbar running median)
- a profile is rejected if more than 25 % of its samples fail, or if fewer than 10 good samples remain
- an instrument with fewer than 20 usable profiles is reported as having no usable data (currently TOP 1)

Many TOP files are dominated by tiny 1–6-sample casts, so the kept/total profile counts can look low
(e.g. TOP 16 keeps 252 of 2877). Those casts have no depth structure to show. Plots are capped at the deepest data,
which is about 200 m for most TOPs and about 790 m for TOP 28.

Cache files are named by instrument (`~/.itp_viewer/itp120.npz`, `top5.npz`, …).

## Definitions

All quantities use TEOS-10 (`gsw`).

- **MLD**: the depth where σθ first exceeds σθ(p_ref) + Δσ, linearly interpolated between levels.
  The defaults are Δσ = 0.1 kg m⁻³ and p_ref = the shallowest good sample (ITPs usually start at 5–7 dbar).
  Profiles whose shallowest good sample is more than 15 dbar below p_ref get no MLD.
- **Mixed-layer S, T, σθ**: means from the top of the profile down to the MLD.
- **Isohaline depth**: the first depth below the MLD where S ≥ S* (default 32; set it to suit the basin).
- **ML deepening potential** = isohaline depth − MLD. This ignores Ekman pumping. It is undefined when the
  mixed layer is already saltier than S*.
  The time series shows **Δ ML deepening potential**, the change since the first valid value in the current date window,
  so it starts at 0. The absolute value is available as "ML deepening potential (isohaline − MLD)" and in the
  profile header. The CSV has the absolute value and the change from the first profile.
- **N²**: from `gsw.Nsquared` on 1-dbar levels, then a NaN-aware running mean (window set in the sidebar).
- **Heat content**: ∫ c_p0 (Θ − Θ_f) dp / g between the two pressures you set, in MJ m⁻². The shallowest good
  value is extended up to the top of the layer when the gap is under 15 dbar. Profiles missing more than 10 % of the layer get no value.
- **Atlantic Water core**: the maximum Θ below the search pressure (default 150 dbar). It is discarded if the
  maximum sits at the bottom of the profile, because then the core wasn't resolved.
- **Depth** is computed from pressure with `gsw.z_from_p` at the ITP's mean latitude. Parameters entered in dbar are
  within about 1 % of metres.

## Files

- `itp_data.py`: catalog, download, parsing of `itpNNgrdMMMM.dat`, gridding and caching
- `derived.py`: TEOS-10 and mixed-layer calculations
- `app.py`: Dash layout and callbacks
- `desktop.py`: native-window launcher and `--self-test`; `build_exe.py`: PyInstaller build;
  `.github/workflows/build-desktop.yml`: cloud build of the Windows app
- `assets/style.css`: styling

Data: Ice-Tethered Profiler program, Woods Hole Oceanographic Institution, https://www2.whoi.edu/site/itp/.
Please acknowledge as WHOI requests when you use the data.

## License

The code is released under the MIT License (see `LICENSE`). The ITP/TOP data are not included in this repository:
they are downloaded from WHOI on first use and remain subject to WHOI's citation and acknowledgement requests.
