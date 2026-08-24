"""Smart Road — detect road distresses and grade the surface with ASTM D6433.

    streamlit run app.py

Weights are pulled from Hugging Face on first use; `scripts/download_models.py`
does the same thing ahead of time.

Detection is cached on the image and the detector settings, so the camera and
severity controls re-run only the ASTM arithmetic. That is what makes them feel
live: the expensive half of the pipeline does not depend on them.
"""
from __future__ import annotations

import io
import time
import tempfile
from pathlib import Path

import numpy as np
import streamlit as st
from PIL import Image, ImageDraw

from smartroad.detect.tiled import Detection, detect_tiled, road_roi
from smartroad.geometry.ipm import Camera
from smartroad.pci.engine import RATING_SCALE
from smartroad.pci.from_detections import pci_from_detections
from smartroad.repair.explain import brief, render
from smartroad.repair.plan import PLAN_DEFAULT_YEARS, compare
from smartroad.pci.from_detections import measure_severities
from smartroad.repair.recommend import NONE, PCI_REQUIRES_WORK, recommend
from smartroad.survey.frames import locate_frames
from smartroad.survey.sections import (assess_sections, coverage_report,
                                       disjoint_windows, effective_band,
                                       spacing_for_coverage, split_into_sections)
from smartroad.survey.video import iter_frames
from smartroad.survey.video import extract_frames, probe_video

ROOT = Path(__file__).resolve().parent
SAMPLES = ROOT / "samples"
HF_REPO = "uzbtrust/smart-road-pci-yolo11"
KAGGLE_URL = "https://www.kaggle.com/datasets/uzbtrust/smartroad-yolo"
GITHUB_URL = "https://github.com/uzbtrust/smart-road"
WEIGHTS = "yolo11l_640_best.pt"

#: Only the first eight heads were trained; see the model card.
TRAINED_CLASSES = tuple(range(8))

COLOURS = {
    "longitudinal_transverse_crack": "#ff6b6b",
    "alligator_crack": "#4dabf7",
    "block_crack": "#ffd43b",
    "patching": "#69db7c",
    "pothole": "#f783ac",
    "weathering_raveling": "#ffa94d",
    "lane_shoulder_drop_off": "#b197fc",
    "marking_manhole": "#868e96",
}
PRETTY = {
    "longitudinal_transverse_crack": "Longitudinal / transverse crack",
    "alligator_crack": "Alligator crack",
    "block_crack": "Block crack",
    "patching": "Patching",
    "pothole": "Pothole",
    "weathering_raveling": "Weathering / raveling",
    "lane_shoulder_drop_off": "Lane / shoulder drop-off",
    "marking_manhole": "Marking / manhole",
}
UNIT_SUFFIX = {"area": "m²", "linear": "m", "count": "×"}

ASSUMPTIONS = """
Detections become square metres and metres on the road plane by inverse
perspective mapping, those become densities over the measured surface, and ASTM
D6433's deduct-value curves turn the densities into a PCI between 0 and 100.

The engine reproduces the worked example printed in ASTM D6433-07: the standard
gives max CDV **51** and PCI **49**, this gives **51.4** and **48.6**.

What this figure is **not**:

- **A certified sample-unit PCI.** ASTM's asphalt sample unit is 232 ± 93 m²;
  this frame covers {area:.0f} m². Aggregating frames into real sample units at
  a surveyed chainage is what **Street survey** mode does.
- **Fully severity-aware.** Cracks ASTM grades by width are measured from the
  image; everything else falls back to `{sev}`. The count of each is shown
  beside the score, because alligator cracking is graded by pattern and
  potholes by depth, and a crack too far from the camera cannot resolve the
  10 mm boundary either way.
- **Insensitive to camera height.** Both the distress and the surface grow with
  the {h:.2f} m, but not in step — the measured band is a fixed ground depth — so
  they do not cancel. Measured: 1.95 m to 2.60 m took an area density from 7.6 %
  to 13.3 %. The 1.70 m default is not a guess: the survey team measured the
  phone camera at 170 cm above the asphalt.

`Marking / manhole` is detected but never graded — markings and manhole covers
are not pavement distresses. They are in the class list because they are what a
detector most often mistakes for one.
"""

st.set_page_config(page_title="Smart Road — ASTM D6433 PCI",
                   page_icon="🛣️", layout="wide",
                   initial_sidebar_state="expanded")

# The tokens below are the marketing site's dark palette and type scale, copied
# rather than approximated: the app and the site are one product, and a juror
# moves between them in a single click. Anything Streamlit paints before this
# stylesheet loads is set in .streamlit/config.toml instead.
st.markdown("""
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500;600&family=IBM+Plex+Sans:wght@400;500;600;700&display=swap" rel="stylesheet">
<style>
  :root {
    --font-sans:"IBM Plex Sans","Helvetica Neue",Arial,sans-serif;
    --font-mono:"IBM Plex Mono",ui-monospace,SFMono-Regular,Menlo,monospace;
    --plane:#0d0d0d; --surface-1:#151513; --surface-2:#1c1c1a; --surface-3:#2c2c2a;
    --surface-inset:#0a0a09;
    --ink-1:#f7f7f4; --ink-2:#c3c2b7; --ink-3:#8a8880;
    --line-1:rgba(255,255,255,.10); --line-2:rgba(255,255,255,.18);
    --brand-orange:#F8A519; --brand-orange-ink:#1A1A19;
    --track-label:.11em; --track-heading:-.014em; --track-display:-.022em;
  }
  html, body, .stApp, [class*="css"] { font-family: var(--font-sans); }
  .stApp { background: var(--plane); color: var(--ink-1); }
  /* Streamlit sets Source Sans on its own markdown containers with a selector
     that outranks anything on body, so the face has to be claimed here too.
     The mono rule below is deliberately later: it has to win back the values. */
  [data-testid="stMarkdownContainer"], [data-testid="stMarkdownContainer"] *,
  .sr-title, .sr-sub, .sr-links, .sr-card, .sr-stat, .sr-note, .sr-partner,
  h1, h2, h3, h4, h5, button, label, input, select { font-family: var(--font-sans); }
  .block-container { padding-top: 2.4rem; max-width: 1500px; }
  #MainMenu, footer, .stAppDeployButton, header[data-testid="stHeader"] { visibility: hidden; }
  ::selection { background: rgba(248,165,25,.28); }
  /* Sidebar reads as an instrument panel, not a navigation column: one plane
     back from the page, separated by a rule rather than a shadow. */
  section[data-testid="stSidebar"] { background: var(--surface-1); border-right: 1px solid var(--line-1); }
  section[data-testid="stSidebar"] h3 { font-size: 12px; letter-spacing: var(--track-label);
      text-transform: uppercase; font-weight: 600; color: var(--ink-3);
      margin: 1.6rem 0 .5rem 0; }
  section[data-testid="stSidebar"] label { font-size: 13px; color: var(--ink-2); }
  /* Values are mono, labels are not. A number the reader may check belongs in a
     face where the digits line up; a word does not. */
  [data-testid="stMetricValue"], .stSlider [data-testid="stTickBarMin"],
  .stSlider [data-testid="stTickBarMax"], .sr-chain, .sr-stat .v, .sr-card .val,
  code, pre { font-family: var(--font-mono); font-variant-numeric: tabular-nums; }
  .sr-title { font-size: 38px; font-weight: 700; letter-spacing: var(--track-display);
              line-height: 1.08; margin: 0 0 .35rem 0; color: var(--ink-1); }
  .sr-sub   { font-size: 18px; line-height: 1.5; color: var(--ink-2); margin: 0 0 .5rem 0;
              max-width: 66ch; }
  .sr-links { font-size: 13px; color: var(--ink-3); margin-bottom: 1.8rem; }
  .sr-links a { text-decoration: none; color: var(--ink-3);
                border-bottom: 1px solid var(--line-2); }
  .sr-links a:hover { color: var(--brand-orange); border-bottom-color: var(--brand-orange); }
  .sr-card { border-radius: 10px; padding: 1.35rem 1.5rem; }
  .sr-card .lbl  { font-size: 11px; letter-spacing: var(--track-label); font-weight: 600;
                   text-transform: uppercase; opacity: .82; }
  .sr-card .val  { font-size: 96px; font-weight: 700; line-height: .92;
                   letter-spacing: var(--track-display); margin: .1rem 0; }
  .sr-card .rate { font-size: 21px; font-weight: 600; letter-spacing: var(--track-heading); }
  .sr-stat { border: 1px solid var(--line-1); border-radius: 4px; padding: .85rem 1rem;
             background: var(--surface-1); }
  .sr-stat .k { font-size: 11px; letter-spacing: var(--track-label); color: var(--ink-3);
                text-transform: uppercase; font-weight: 600; }
  .sr-stat .v { font-size: 27px; font-weight: 600; color: var(--ink-1);
                letter-spacing: var(--track-heading); }
  .sr-stat .u { font-size: 13px; color: var(--ink-3); font-weight: 400; }
  /* The deduct chain is the evidence the score is not a black box, so it gets a
     surface of its own rather than sitting loose on the page. */
  .sr-chain { font-size: 14px; line-height: 1.9; color: var(--ink-2);
              background: var(--surface-inset); border: 1px solid var(--line-1);
              border-radius: 4px; padding: .9rem 1.1rem; }
  .sr-chip { display:inline-block; padding:.14rem .5rem; border-radius:3px;
             background: var(--surface-3); color: var(--ink-1); margin-right:.3rem;
             font-family: var(--font-mono); font-size: 13px; }
  .sr-note { font-size: 13px; line-height: 1.5; color: var(--ink-3); max-width: 74ch; }
  .sr-partner { border-left: 2px solid var(--brand-orange); padding: .55rem 0 .55rem .95rem;
                font-size: 13px; line-height: 1.6; color: var(--ink-3); max-width: 74ch; }
  .sr-partner a { color: var(--ink-2); }
  h1, h2, h3, h4, h5 { font-family: var(--font-sans); letter-spacing: var(--track-heading);
                       color: var(--ink-1); }
  .main h5 { font-size: 11px; letter-spacing: var(--track-label); text-transform: uppercase;
             color: var(--ink-3); font-weight: 600; margin-top: 1.6rem; }
  [data-testid="stExpander"] { border: 1px solid var(--line-1); border-radius: 4px;
                               background: var(--surface-1); }
  [data-testid="stExpander"] summary { font-size: 14px; color: var(--ink-2); }
  [data-testid="stDataFrame"] { border: 1px solid var(--line-1); border-radius: 4px; }
  .stProgress > div > div > div > div { background: var(--brand-orange); }
  .stButton button, .stDownloadButton button { border-radius: 4px; font-weight: 600; }
  :focus-visible { outline: 2px solid var(--brand-orange); outline-offset: 2px; }
</style>
""", unsafe_allow_html=True)


# ───────────────────────────────────────────────────────────────── model
@st.cache_resource(show_spinner="Fetching weights from Hugging Face…")
def load_model():
    from huggingface_hub import hf_hub_download
    from ultralytics import YOLO

    local = ROOT / "models" / WEIGHTS
    return YOLO(str(local) if local.exists() else hf_hub_download(HF_REPO, WEIGHTS))


@st.cache_resource
def pick_device() -> str:
    import torch

    if torch.cuda.is_available():
        return "cuda"
    return "mps" if torch.backends.mps.is_available() else "cpu"


def _detect(frame: np.ndarray, conf: float, tiled: bool, overlap: float,
            top: float) -> list[Detection]:
    model = load_model()
    h, w = frame.shape[:2]
    roi = road_roi(w, h, top_fraction=top)
    if tiled:
        return detect_tiled(model, frame, tile=640, overlap=overlap, roi=roi,
                            conf=conf, classes=TRAINED_CLASSES, device=pick_device())
    res = model.predict(frame, imgsz=640, conf=conf, device=pick_device(),
                        classes=list(TRAINED_CLASSES), verbose=False)[0]
    out = [Detection(*map(float, b.xyxy[0].tolist()), float(b.conf), int(b.cls))
           for b in res.boxes]
    return [d for d in out if d.y2 >= roi[1]]


@st.cache_data(show_spinner=False, max_entries=24)
def detect_image(image_bytes: bytes, conf: float, tiled: bool, overlap: float,
                 top: float) -> list[Detection]:
    """Cached so the camera and severity controls never trigger inference."""
    frame = np.array(Image.open(io.BytesIO(image_bytes)).convert("RGB"))
    return _detect(frame, conf, tiled, overlap, top)


@st.cache_data(show_spinner=False, max_entries=6)
def detect_video(video_bytes: bytes, every_s: float, max_frames: int, conf: float,
                 tiled: bool, overlap: float, top: float):
    """Sample a clip and detect on each frame. Returns (time, jpeg, detections)."""
    with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as fh:
        fh.write(video_bytes)
        clip = Path(fh.name)
    try:
        frames = extract_frames(clip, every_s=every_s, max_frames=max_frames,
                                long_side=1280)
        bar = st.progress(0.0, text="Analysing frames…")
        out = []
        for i, (t, path) in enumerate(frames, 1):
            img = Image.open(path).convert("RGB")
            out.append((t, path.read_bytes(), _detect(np.array(img), conf, tiled,
                                                      overlap, top)))
            bar.progress(i / len(frames), text=f"Analysing frame {i} of {len(frames)}…")
        bar.empty()
        return out
    finally:
        clip.unlink(missing_ok=True)


# ───────────────────────────────────────────────────────────────── drawing
def draw(image: Image.Image, dets, names, roi) -> Image.Image:
    canvas = image.copy()
    d = ImageDraw.Draw(canvas, "RGBA")
    w = max(2, canvas.width // 480)
    d.rectangle(roi, outline=(0, 210, 106, 190), width=w)
    for det in dets:
        colour = COLOURS.get(names.get(det.class_id, ""), "#ffffff")
        d.rectangle(det.as_xyxy(), outline=colour, width=w + 1)
    return canvas


def band(pci: float) -> tuple[str, str]:
    return next((r[1], r[2]) for r in RATING_SCALE if pci >= r[0])


def ink_for(colour: str) -> str:
    """ASTM's band colours run pale yellow to near-black; follow the background."""
    r, g, b = (int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return "#0b0b0c" if 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.45 else "#ffffff"


def scale_bar(pci: float) -> str:
    bands = sorted(RATING_SCALE, key=lambda b: b[0])
    segs = []
    for i, (lo, label, colour) in enumerate(bands):
        hi = bands[i + 1][0] if i + 1 < len(bands) else 100.0
        segs.append(f'<div style="flex:{hi - lo};background:{colour}" title="{label}"></div>')
    return f"""
    <div style="margin:.55rem 0 .2rem 0">
      <div style="display:flex;height:11px;border-radius:6px;overflow:hidden">{''.join(segs)}</div>
      <div style="position:relative;height:20px">
        <div style="position:absolute;left:{max(0, min(100, pci)):.1f}%;
                    transform:translateX(-50%);font-size:1.05rem;line-height:1">▲</div>
      </div>
      <div style="display:flex;justify-content:space-between;font-size:.7rem;opacity:.55">
        <span>0 Failed</span><span>55 Fair</span><span>100 Good</span>
      </div>
    </div>"""


def score_card(result) -> None:
    colour = band(result.pci)[1]
    st.markdown(
        f'<div class="sr-card" style="background:{colour};color:{ink_for(colour)}">'
        f'<div class="lbl">PAVEMENT CONDITION INDEX</div>'
        f'<div class="val">{result.pci:.0f}</div>'
        f'<div class="rate">{result.rating}</div></div>', unsafe_allow_html=True)
    st.markdown(scale_bar(result.pci), unsafe_allow_html=True)


def breakdown(result, n_boxes: int) -> None:
    """Densities and the deduct chain. `n_boxes` is only the count shown.

    A frame passes the detections it drew; a section passes the total across
    every frame that measured it, and neither has a list the other would
    recognise, so the count is what crosses the boundary.
    """
    a, b = st.columns(2)
    a.markdown(f'<div class="sr-stat"><div class="k">Surface measured</div>'
               f'<div class="v">{result.inspected_area_m2:.0f}<span class="u"> m²</span>'
               f'</div></div>', unsafe_allow_html=True)
    b.markdown(f'<div class="sr-stat"><div class="k">Distress types</div>'
               f'<div class="v">{len(result.quantities)}'
               f'<span class="u"> / {n_boxes} boxes</span></div></div>',
               unsafe_allow_html=True)
    if not result.quantities:
        st.info("No gradable distress inside the measurable band.")
        return
    st.markdown("##### Densities")
    st.dataframe(
        [{"Distress": PRETTY.get(q.distress, q.distress).replace("_", " "),
          "n": q.detections,
          "Quantity": f"{q.amount:.1f} {UNIT_SUFFIX[q.unit]}",
          "Density": f"{q.density_pct:.2f} %"} for q in result.quantities],
        hide_index=True, use_container_width=True)
    st.markdown("##### How ASTM gets from there to the score")
    chain = " ".join(f'<span class="sr-chip">{d:.1f}</span>' for d in result.deduct_values)
    st.markdown(f'<div class="sr-chain">deduct values &nbsp;{chain}<br>'
                f'corrected (q = {result.q}) &nbsp;<b>{result.max_cdv:.1f}</b><br>'
                f'PCI = 100 − {result.max_cdv:.1f} = <b>{result.pci:.1f}</b></div>',
                unsafe_allow_html=True)


#: One colour per strategy. Deliberately not the ASTM palette -- that palette
#: is the chart's background, saying what condition each height means, and a
#: line drawn in it would read as a band rather than as a plan.
STRATEGY_INK = {
    "do_nothing": "#e0555f",
    "treat_now": "#f8a519",
    "treat_when_required": "#54c7f0",
}

#: SVG user units. The chart is scaled by the viewBox, so these set proportion
#: rather than size, and the margins are what the axis labels need at the font
#: size the page renders them in.
CHART_W, CHART_H = 640.0, 250.0
CHART_L, CHART_R, CHART_T, CHART_B = 32.0, 634.0, 10.0, 218.0


def _x(i: int, n: int) -> float:
    return CHART_L if n < 2 else CHART_L + i * (CHART_R - CHART_L) / (n - 1)


def _y(pci: float) -> float:
    return CHART_T + (1.0 - max(0.0, min(100.0, pci)) / 100.0) * (CHART_B - CHART_T)


def _bands_svg() -> str:
    """ASTM's rating scale as the chart's background.

    The reader already learned this palette from the score card, so putting it
    behind the lines means a height on this chart carries a meaning without a
    second legend. Kept faint: it is the ground the lines stand on, not a
    series competing with them.
    """
    out, top = [], 100.0
    for threshold, label, colour in RATING_SCALE:
        y0, y1 = _y(top), _y(threshold)
        out.append(
            f'<rect x="{CHART_L:.1f}" y="{y0:.1f}" width="{CHART_R - CHART_L:.1f}" '
            f'height="{max(0.0, y1 - y0):.1f}" fill="{colour}" opacity="0.13"/>')
        if y1 - y0 > 15:
            out.append(
                f'<text x="{CHART_R - 4:.1f}" y="{(y0 + y1) / 2 + 3:.1f}" '
                f'text-anchor="end" font-size="8" fill="{colour}" opacity="0.85">'
                f'{label}</text>')
        top = threshold
    return "".join(out)


def _axes_svg(points) -> str:
    out = []
    for pci in (0, 25, 50, 75, 100):
        y = _y(pci)
        out.append(f'<line x1="{CHART_L:.1f}" y1="{y:.1f}" x2="{CHART_R:.1f}" '
                   f'y2="{y:.1f}" stroke="#ffffff" stroke-opacity="0.07"/>')
        out.append(f'<text x="{CHART_L - 5:.1f}" y="{y + 3:.1f}" text-anchor="end" '
                   f'font-size="9" fill="#f7f7f4" opacity="0.5">{pci}</text>')

    n = len(points)
    step = max(1, (n - 1) // 6)
    for i in range(0, n, step):
        out.append(
            f'<text x="{_x(i, n):.1f}" y="{CHART_B + 15:.1f}" text-anchor="middle" '
            f'font-size="9" fill="#f7f7f4" opacity="0.5">{points[i].year}</text>')

    # Soataliyev's own constraint, drawn because a plan that crosses it is in
    # breach of the rule the plan was made under.
    y = _y(PCI_REQUIRES_WORK)
    out.append(f'<line x1="{CHART_L:.1f}" y1="{y:.1f}" x2="{CHART_R:.1f}" y2="{y:.1f}" '
               f'stroke="#f7f7f4" stroke-opacity="0.45" stroke-width="1" '
               f'stroke-dasharray="5 4"/>')
    out.append(f'<text x="{CHART_L + 4:.1f}" y="{y - 4:.1f}" font-size="8.5" '
               f'fill="#f7f7f4" opacity="0.62">'
               f'PCI {PCI_REQUIRES_WORK:.0f} — work required below this</text>')
    return "".join(out)


def _series_svg(key: str, strategy) -> str:
    ink = STRATEGY_INK.get(key, "#f7f7f4")
    pts = strategy.points
    n = len(pts)
    path = " ".join(f"{_x(i, n):.1f},{_y(p.pci):.1f}" for i, p in enumerate(pts))
    out = [f'<polyline points="{path}" fill="none" stroke="{ink}" '
           f'stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round"/>']

    treated = {i.year: i for i in strategy.interventions}
    for i, p in enumerate(pts):
        x, y = _x(i, n), _y(p.pci)
        fired = treated.get(p.year)
        tip = f"{p.year} · PCI {p.pci:.0f} ({p.rating})"
        if fired:
            # The year a treatment fired. The tooltip carries the pre-treatment
            # figure because the point itself plots the year's end state, and
            # the dip is the reason the money was spent.
            tip += (f" — {fired.rung.uz_name}, from {fired.pci_before:.0f}"
                    f", +{fired.gain:.0f}")
            out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="6" fill="none" '
                       f'stroke="{ink}" stroke-width="1.6" opacity="0.75"/>')
            out.append(f'<line x1="{x:.1f}" y1="{_y(fired.pci_before):.1f}" '
                       f'x2="{x:.1f}" y2="{y:.1f}" stroke="{ink}" '
                       f'stroke-width="1.4" stroke-dasharray="2 2" opacity="0.8"/>')
        out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{3.4 if fired else 2.6}" '
                   f'fill="{ink}"><title>{strategy.name} · {tip}</title></circle>')
        # An invisible wide target, so the tooltip does not need a steady hand.
        out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="11" fill="transparent">'
                   f'<title>{strategy.name} · {tip}</title></circle>')
    return "".join(out)


def forecast_chart(plans: dict) -> str:
    """The three strategies as lines over the ASTM bands.

    The earlier version of this drew each strategy as a row of coloured cells,
    on the argument that the shape was all a reader needed. It was not: cells
    cannot show two strategies converging, cannot show how far a treatment
    lifts the road in the year it happens, and cannot be read against a
    threshold. All three are the substance of the decision, so this is a chart.
    """
    points = next(iter(plans.values())).points
    body = (_bands_svg() + _axes_svg(points)
            + "".join(_series_svg(k, s) for k, s in plans.items()))
    svg = (f'<svg viewBox="0 0 {CHART_W:.0f} {CHART_H:.0f}" '
           f'style="width:100%;height:auto;display:block;min-height:230px" '
           f'role="img" '
           f'aria-label="PCI forecast under three maintenance strategies">'
           f'{body}</svg>')

    legend = []
    for key, s in plans.items():
        ink = STRATEGY_INK.get(key, "#f7f7f4")
        cost = f"{s.cost_units:.0f} units" if s.cost_units else "no spend"
        below = (f'<span style="color:#e0555f">{s.years_below_threshold} yr below</span>'
                 if s.years_below_threshold else
                 '<span style="opacity:.55">never below</span>')
        legend.append(
            f'<div style="display:flex;align-items:baseline;gap:.45rem;'
            f'font-size:.72rem;padding:.12rem 0">'
            f'<span style="width:11px;height:3px;border-radius:2px;'
            f'background:{ink};flex:none;transform:translateY(-3px)"></span>'
            f'<b style="flex:1">{s.name}</b>'
            f'<span style="opacity:.75">mean {s.mean_pci:.0f} · '
            f'ends {s.final_pci:.0f} · {cost} · </span>{below}</div>')
    return svg + "".join(legend)


def repair_card(result):
    """What to do about it, what it buys, and what it would cost.

    The PCI is the measurement; this is the decision, and it is the half a road
    authority actually buys. Everything shown here is decided by the tables in
    `smartroad.repair`, from ASTM D6433 Appendix X1 for the mechanism, Mathew &
    Isaac Table 1 for the gain and Soataliyev Table 3.1 for the cost. Nothing
    on this screen is inferred by a model.
    """
    rec = recommend(result)
    st.markdown("##### What to do about it")

    if rec.rung is NONE:
        st.markdown(
            f'<div class="sr-chain">No work is worth doing at PCI '
            f'{rec.pci_now:.1f}. Both sources agree there: Mathew &amp; Isaac '
            f'record no treatment above PCI 80, and Soataliyev\'s own '
            f'constraint stops at the equivalent roughness.</div>',
            unsafe_allow_html=True)
        return rec

    after = band(rec.pci_after)[1]
    lo, hi = rec.cost_units or (0, 0)
    st.markdown(
        f'<div class="sr-chain">'
        f'<b style="font-size:1.05rem">{rec.rung.uz_name}</b> — {rec.rung.work}<br>'
        f'chosen because of <b>{rec.driver.replace("_", " ")}</b><br><br>'
        f'PCI {rec.pci_now:.1f} → <b style="color:{after}">{rec.pci_after:.1f}</b> '
        f'({rec.rating_after}), <b>+{rec.gain:.0f}</b> points<br>'
        f'cost <b>{lo:.0f}–{hi:.0f}</b> units '
        f'<span style="opacity:.6">(Soataliyev 2024, Table 3.1)</span>'
        f'</div>', unsafe_allow_html=True)

    return rec


def forecast_section(rec) -> None:
    """The consequence over time, at the page's full width.

    Separated from `repair_card` because the two want different room. The
    treatment is three lines and belongs beside the score; the forecast is a
    chart, and squeezed into a third of the page its bands collapse into
    stripes and its lines cross where they do not.
    """
    if rec is None or rec.rung is NONE:
        return
    st.divider()
    left, right = st.columns([1.9, 1], gap="large")
    with left:
        st.markdown("##### What happens next")
        years = st.slider("Planning horizon (years)", 5, 25, PLAN_DEFAULT_YEARS,
                          key="plan_years",
                          help="How far ahead to carry the decline. A longer "
                               "horizon favours treating early, because the "
                               "repair that prevention avoids has time to fall "
                               "due inside it.")
        plans = compare(rec.pci_now, recommended=rec.rung, years=years)
        st.markdown(forecast_chart(plans), unsafe_allow_html=True)
        st.markdown(
            '<div class="sr-note">Decline at the rate Soataliyev measured on '
            'four Tashkent-region roads, \u22122.05 PCI a year. Gains are Mathew '
            '&amp; Isaac Table 1, applied at the condition the road is in when '
            'the work happens. Neither source knows this street\u2019s age, so '
            'this is the shape of the choice, not a dated forecast.</div>',
            unsafe_allow_html=True)
    with right:
        st.markdown("##### The report")
        lang = st.radio("Language", ("uz", "ru", "en"), horizontal=True,
                        format_func={"uz": "O\u2018zbekcha", "ru": "\u0420\u0443\u0441\u0441\u043a\u0438\u0439",
                                     "en": "English"}.get,
                        key="explain_lang", label_visibility="collapsed")
        st.markdown(render(brief(rec, lang=lang, strategies=plans)))


def chainage_strip(assessments) -> str:
    """The street end to end, each section coloured by its PCI.

    Widths are proportional to length, not to section count, because the last
    section of a street is usually a stub and drawing it the same width as a
    full one misrepresents where the road actually is.
    """
    span = sum(a.section.length_m for a in assessments) or 1.0
    cells = "".join(
        f'<div style="flex:{a.section.length_m / span:.4f};height:34px;'
        f'background:{band(a.pci)[1]};color:{ink_for(band(a.pci)[1])};'
        f'display:flex;align-items:center;justify-content:center;'
        f'font-size:.7rem;font-weight:700" '
        f'title="{a.section.start_m:.0f}-{a.section.end_m:.0f} m — PCI '
        f'{a.pci:.0f} ({a.rating}), {a.section.coverage_fraction*100:.0f}% '
        f'measured">{a.pci:.0f}</div>'
        for a in assessments)
    first, last = assessments[0].section, assessments[-1].section
    return (f'<div style="display:flex;gap:2px;border-radius:8px;overflow:hidden">'
            f'{cells}</div>'
            f'<div style="display:flex;justify-content:space-between;'
            f'font-size:.72rem;opacity:.55;margin-top:.3rem">'
            f'<span>{first.start_m:.0f} m</span>'
            f'<span>{last.end_m:.0f} m</span></div>')


def street_survey(video_bytes: bytes, gpx_bytes: bytes, *, section_m: float,
                  max_frames: int):
    """Grade a whole street from a drive and its GPS track.

    Frames are spaced by distance rather than by time, because a frame measures
    a band of fixed depth ahead of the camera and it is that depth, not a
    duration, which decides whether the frames tile the road. Severity is
    measured while each frame is decoded and the pixels are then released.
    """
    with tempfile.NamedTemporaryFile(suffix=Path(name).suffix, delete=False) as fh:
        fh.write(video_bytes)
        video = Path(fh.name)
    with tempfile.NamedTemporaryFile(suffix=".gpx", delete=False) as fh:
        fh.write(gpx_bytes)
        gpx = Path(fh.name)

    try:
        info = probe_video(video)
        long_side = 1280
        w = min(long_side, info.width)
        h = round(info.height * w / info.width)
        camera = Camera.create(width=w, height=h, height_m=height_m,
                               focal_35mm=focal_35, horizon_row=horizon * h)
        roi = road_roi(w, h, top_fraction=top)
        near, far = effective_band(camera, roi, 3.0, far_m)
        step = spacing_for_coverage(camera, roi, 3.0, far_m)

        # Without the cap, to find out whether the cap is what stopped us.
        # coverage_report measures the span the frames reached, so a truncated
        # survey reports 100% of a shorter street and looks complete.
        wanted = locate_frames(video, gpx, every_m=step)
        geo = wanted[:max_frames]
        if not geo:
            return None, "No frames of that clip fall on the track."
        truncated = len(wanted) - len(geo)

        by_frame, sev_by_frame = {}, {}
        bar = st.progress(0.0, text=f"Grading {len(geo)} frames…")
        times = [g.t_s for g in geo]
        for i, (t_s, pil) in enumerate(
                iter_frames(video, long_side=long_side, at_times=times), 1):
            frame = np.asarray(pil.convert("RGB"))
            dets = _detect(frame, conf, tiled, overlap, top)
            by_frame[t_s] = dets
            sev_by_frame[t_s] = measure_severities(
                dets, camera, class_names=names, image=frame)
            bar.progress(i / len(geo), text=f"Grading frame {i} of {len(geo)}…")
        bar.empty()

        windows = disjoint_windows(geo, near_m=near, far_m=far)
        sections = split_into_sections(windows, section_m=section_m)
        graded = assess_sections(sections, by_frame, camera, severity=severity,
                                 class_names=names, roi=roi,
                                 severities_by_frame=sev_by_frame)
        return {"graded": graded, "coverage": coverage_report(windows),
                "band": (near, far), "step": step, "frames": len(geo),
                "truncated": truncated,
                "reachable_m": wanted[-1].chainage_m - wanted[0].chainage_m,
                "camera": camera}, None
    except ValueError as exc:
        return None, str(exc)
    finally:
        video.unlink(missing_ok=True)
        gpx.unlink(missing_ok=True)


def severity_row(scores: dict[str, float], chosen: str, result=None) -> None:
    """PCI at all three ASTM severities, with the selected one marked.

    The detector cannot tell low from high, so a single number would imply a
    precision the input does not have. Showing the whole range makes the size of
    that uncertainty part of the answer instead of a footnote.

    Where severities were measured from crack width the range narrows, and
    those detections do not move with the control at all. The note underneath
    says how many, because a spread of three numbers means something different
    when most of the input is pinned to a measurement.
    """
    cells = []
    for sev in ("low", "medium", "high"):
        pci = scores[sev]
        colour = band(pci)[1]
        on = sev == chosen
        cells.append(
            f'<div style="flex:1;text-align:center;padding:.5rem .2rem;'
            f'border-radius:9px;background:{colour};color:{ink_for(colour)};'
            f'opacity:{1 if on else .38};'
            f'outline:{"2px solid #fff" if on else "none"};outline-offset:1px">'
            f'<div style="font-size:.62rem;letter-spacing:.1em;font-weight:700;'
            f'text-transform:uppercase">{sev}</div>'
            f'<div style="font-size:1.5rem;font-weight:800;line-height:1.1">'
            f'{pci:.0f}</div></div>')
    st.markdown('<div style="display:flex;gap:.4rem;margin:.2rem 0 .1rem 0">'
                + "".join(cells) + "</div>", unsafe_allow_html=True)
    source = getattr(result, "severity_source", None) or {}
    measured, assumed = source.get("measured", 0), source.get("assumed", 0)
    if measured and assumed:
        note = (f'<b>{measured} of {measured + assumed}</b> severities measured '
                f'from crack width; the other {assumed} follow this control. '
                f'ASTM grades alligator cracking by pattern and potholes by '
                f'depth, and a crack too far off cannot resolve the 10 mm '
                f'boundary.')
    elif measured:
        note = (f'All <b>{measured}</b> severities measured from crack width. '
                f'This control changes nothing here.')
    else:
        note = ('Same detections, graded at each ASTM severity. Nothing here '
                'could be measured, so this is the range the answer really '
                'occupies.')
    st.markdown(f'<div class="sr-note">{note}</div>', unsafe_allow_html=True)


# ───────────────────────────────────────────────────────────────── header
st.markdown('<div class="sr-title">Smart Road</div>', unsafe_allow_html=True)
st.markdown('<div class="sr-sub">Road-surface distresses detected and graded through '
            '<b>ASTM D6433</b> — the standard that turns a distress survey into a '
            'Pavement Condition Index.</div>', unsafe_allow_html=True)
st.markdown(f'<div class="sr-links"><a href="{GITHUB_URL}">Code</a> · '
            f'<a href="https://huggingface.co/{HF_REPO}">Weights</a> · '
            f'<a href="{KAGGLE_URL}">Dataset</a></div>', unsafe_allow_html=True)

# ───────────────────────────────────────────────────────────────── controls
with st.sidebar:
    mode = st.radio("Input", ["Photograph", "Drive video", "Street survey"],
                    horizontal=True)

    payload = name = None
    gpx_payload = None
    if mode == "Photograph":
        pics = sorted(SAMPLES.glob("*.jpg")) if SAMPLES.is_dir() else []
        src = st.radio("Source", ["Sample", "Upload"], horizontal=True,
                       label_visibility="collapsed", disabled=not pics,
                       index=0 if pics else 1)
        if src == "Sample" and pics:
            p = st.selectbox("Sample", pics, format_func=lambda x: x.stem.replace("_", " "))
            payload, name = p.read_bytes(), p.name
        else:
            up = st.file_uploader("Road photograph", type=["jpg", "jpeg", "png"],
                                  help="jpg, jpeg or png. To upload a video, "
                                       "switch Input to Drive video first — the "
                                       "file picker filters by the mode you are in.")
            if up:
                payload, name = up.read(), up.name
    else:
        vids = sorted(SAMPLES.glob("*.mp4")) if SAMPLES.is_dir() else []
        src = st.radio("Source", ["Sample", "Upload"], horizontal=True,
                       label_visibility="collapsed", disabled=not vids,
                       index=0 if vids else 1)
        if src == "Sample" and vids:
            p = st.selectbox("Sample clip", vids, format_func=lambda x: x.stem.replace("_", " "))
            payload, name = p.read_bytes(), p.name
        else:
            up = st.file_uploader("Drive video", type=["mp4", "mov", "m4v"],
                                  help="mp4, mov or m4v. To upload a photograph, "
                                       "switch Input to Photograph first — the "
                                       "file picker filters by the mode you are in.")
            if up:
                payload, name = up.read(), up.name
        every_s = st.slider("Sample every (s)", 0.5, 5.0, 1.0, 0.5)
        max_frames = st.slider("Max frames", 4, 40, 15, 1)

    if mode == "Street survey":
        st.caption("A drive and its GPS track become PCI per section of road, "
                   "at real chainage. This is the survey a road authority buys; "
                   "the other two modes grade a picture.")
        pair = (SAMPLES / "yangizamon_survey_60s.mp4",
                SAMPLES / "yangizamon_survey.gpx")
        has_pair = all(p.exists() for p in pair)
        src = st.radio("Source", ["Sample", "Upload"], horizontal=True,
                       label_visibility="collapsed", disabled=not has_pair,
                       index=0 if has_pair else 1, key="survey_src")
        if src == "Sample" and has_pair:
            payload, name = pair[0].read_bytes(), pair[0].name
            gpx_payload = pair[1].read_bytes()
            st.caption("Yangi Zamon street, 60 s of the forward pass with the "
                       "track recorded beside it — chainage 507 to 814 m.")
        else:
            up_v = st.file_uploader("Drive video", type=["mp4", "mov", "m4v"],
                                    key="survey_video")
            up_g = st.file_uploader("GPS track (.gpx)", type=["gpx"],
                                    key="survey_gpx",
                                    help="The track recorded during the same "
                                         "drive. Frame times are matched to it "
                                         "by clock, so the clip must still "
                                         "carry the moment it was recorded — a "
                                         "re-encode usually strips that.")
            if up_v and up_g:
                payload, name = up_v.read(), up_v.name
                gpx_payload = up_g.read()
        section_m = st.slider("Section length (m)", 50, 500, 100, 50,
                              help="300 m matches the hand survey this project "
                                   "is validated against; the sample clip is "
                                   "only 307 m long, so it starts at 100.")
        max_frames = st.slider("Frame budget", 20, 400, 60, 20,
                               help="Frames are spaced by distance so they tile "
                                    "the road with no gaps. Too few and the "
                                    "survey simply stops early — it says by how "
                                    "much, and the part it did reach is still "
                                    "complete.")

    st.markdown("### Distress severity")
    severity = st.select_slider(
        "ASTM severity applied to every detection",
        ["low", "medium", "high"], value="medium",
        help="ASTM grades each distress low, medium or high, and each has its "
             "own deduct curve. The detector has no severity head, so one grade "
             "is applied to everything — this is the largest genuine uncertainty "
             "in the score.")

    st.markdown("### Detection")
    conf = st.slider("Detection confidence", 0.05, 0.90, 0.25, 0.05,
                     help="Minimum score a box needs to be counted.")
    tiled = st.toggle("Tiled inference", value=True,
                      help="Detect on overlapping 640 px tiles instead of resizing "
                           "the whole frame to 640. On a 4 K frame that resize is "
                           "6×, and a crack four pixels wide in training falls "
                           "below one pixel.")
    overlap = st.slider("Tile overlap", 0.0, 0.5, 0.20, 0.05, disabled=not tiled,
                        help="How much neighbouring tiles share. Without overlap "
                             "a distress on a seam is seen only as fragments.")
    top = st.slider("Sky cut-off", 0.0, 0.90, 0.45, 0.05,
                    help="Fraction of frame height ignored as sky and horizon.")

    st.markdown("### Camera geometry")
    st.caption("These set the pixel-to-metre mapping. Changing them is instant — "
               "detection is cached, only the ASTM arithmetic re-runs.")
    height_m = st.number_input("Camera height above road (m)", 0.5, 4.0, 1.70, 0.05,
                               help="A distress and the surface it sits on both "
                                    "scale with height², so for area distresses "
                                    "the two largely cancel in the density. It "
                                    "bites hardest on cracks and potholes, whose "
                                    "quantity is a length or a count. The 1.70 m "
                                    "default is the survey team's own "
                                    "measurement of the phone camera; the Ford "
                                    "platform sits at 2.85 m.")
    focal_35 = st.number_input("Focal length, 35 mm equivalent (mm)", 10.0, 100.0,
                               25.0, 1.0, help="From the camera's EXIF. Wrong here "
                                               "and every distance is wrong.")
    horizon = st.slider("Horizon row (fraction of height)", 0.0, 0.90, 0.139, 0.005,
                        help="Where the road plane vanishes. Sets the pitch.")
    far_m = st.slider("Measure out to (m)", 4.0, 25.0, 15.0, 1.0,
                      help="Beyond this a pixel stands for square metres of road, "
                           "so detections there are ignored rather than measured.")

if payload is None:
    st.info("Choose a sample or upload your own to begin."
            if mode != "Street survey" else
            "A street survey needs both a drive video and the GPS track "
            "recorded during the same drive.")
    st.stop()

names = dict(load_model().names)


def grade(frame, dets, sev: str | None = None):
    """Grade one frame, measuring every severity that can be measured.

    The frame itself is passed, not just its shape, because severity for the
    width-graded cracks comes out of the pixels. `sev` is the fallback for the
    rest -- alligator by pattern, potholes by depth, and anything too far off
    for 10 mm to span three pixels.
    """
    h, w = frame.shape[:2]
    cam = Camera.create(width=w, height=h, height_m=height_m,
                        focal_35mm=focal_35, horizon_row=horizon * h)
    return pci_from_detections(dets, cam, severity=sev or severity,
                               class_names=names,
                               roi=road_roi(w, h, top_fraction=top),
                               near_m=3.0, far_m=far_m, image=frame)


# ───────────────────────────────────────────────────────────────── photograph
if mode == "Photograph":
    image = Image.open(io.BytesIO(payload)).convert("RGB")
    frame = np.array(image)
    h, w = frame.shape[:2]
    with st.spinner("Detecting…"):
        dets = detect_image(payload, conf, tiled, overlap, top)
    try:
        result = grade(frame, dets)
    except ValueError as exc:
        st.error(str(exc))
        st.stop()

    left, right = st.columns([1.55, 1], gap="large")
    with left:
        st.image(draw(image, dets, names, road_roi(w, h, top_fraction=top)),
                 use_container_width=True)
        seams = sum(1 for d in dets if d.on_seam)
        st.markdown(f'<div class="sr-note">{len(dets)} detections · {w}×{h} px · '
                    f'green outline is the surface searched'
                    + (f' · {seams} box(es) on a tile seam' if seams else '')
                    + '</div>', unsafe_allow_html=True)
        if dets:
            seen = {names.get(d.class_id) for d in dets}
            st.markdown(" ".join(
                f'<span style="display:inline-block;margin:.2rem .35rem .2rem 0;font-size:.8rem">'
                f'<span style="display:inline-block;width:10px;height:10px;border-radius:3px;'
                f'background:{COLOURS.get(n, "#fff")};margin-right:.35rem"></span>'
                f'{PRETTY.get(n, n)}</span>' for n in sorted(seen)),
                unsafe_allow_html=True)
        with st.expander("How this number is produced, and what it assumes"):
            st.markdown(ASSUMPTIONS.format(area=result.inspected_area_m2,
                                           sev=severity, h=height_m))
    with right:
        score_card(result)
        severity_row({s: grade(frame, dets, sev=s).pci
                      for s in ("low", "medium", "high")}, severity, result)
        breakdown(result, len(dets))
        rec = repair_card(result)
        if result.excluded:
            st.markdown('<div class="sr-note">Excluded: '
                        + ", ".join(f"{k} ×{v}" for k, v in result.excluded.items())
                        + "</div>", unsafe_allow_html=True)
    forecast_section(rec)

# ───────────────────────────────────────────────────────────────── video
elif mode == "Drive video":
    with tempfile.NamedTemporaryFile(suffix=Path(name).suffix, delete=False) as fh:
        fh.write(payload)
        tmp = Path(fh.name)
    try:
        info = probe_video(tmp)
    finally:
        tmp.unlink(missing_ok=True)

    st.markdown(f'<div class="sr-note">{name} · {info.label}</div>',
                unsafe_allow_html=True)

    samples = detect_video(payload, every_s, max_frames, conf, tiled, overlap, top)
    if not samples:
        st.error("No frames could be sampled from that clip.")
        st.stop()

    graded = []
    for t, jpeg, dets in samples:
        img = Image.open(io.BytesIO(jpeg)).convert("RGB")
        graded.append((t, img, dets, grade(np.asarray(img), dets)))

    scores = [g[3].pci for g in graded]
    worst = min(graded, key=lambda g: g[3].pci)
    mean = sum(scores) / len(scores)

    def strip_html(upto: int) -> str:
        cells = "".join(
            f'<div style="flex:1;background:{band(p)[1]};height:46px;'
            f'opacity:{1 if i < upto else .12}" title="{t:.1f}s — PCI {p:.0f}"></div>'
            for i, ((t, *_), p) in enumerate(zip(graded, scores)))
        return (f'<div style="display:flex;gap:2px;border-radius:8px;overflow:hidden">'
                f'{cells}</div><div style="display:flex;justify-content:space-between;'
                f'font-size:.72rem;opacity:.55;margin-top:.3rem">'
                f'<span>0 s</span><span>{graded[-1][0]:.0f} s</span></div>')

    st.markdown("#### Condition along the drive")
    play = st.button("▶  Play the drive", type="primary",
                     help="Steps through the sampled frames in order, showing what "
                          "was detected and the score it produced.")

    strip_slot, chart_slot = st.empty(), st.empty()
    play_slot = st.container()

    if play:
        frame_slot = play_slot.empty()
        for i, (t, img, dets, res) in enumerate(graded, 1):
            strip_slot.markdown(strip_html(i), unsafe_allow_html=True)
            chart_slot.line_chart({"PCI": scores[:i]}, height=190)
            colour = band(res.pci)[1]
            with frame_slot.container():
                a, b = st.columns([1.55, 1], gap="large")
                a.image(draw(img, dets, names, road_roi(*img.size, top_fraction=top)),
                        use_container_width=True)
                b.markdown(
                    f'<div class="sr-card" style="background:{colour};'
                    f'color:{ink_for(colour)}"><div class="lbl">{t:.1f} s</div>'
                    f'<div class="val">{res.pci:.0f}</div>'
                    f'<div class="rate">{res.rating}</div></div>',
                    unsafe_allow_html=True)
                b.markdown(f'<div class="sr-note" style="margin-top:.6rem">'
                           f'{len(dets)} detections · '
                           f'{res.inspected_area_m2:.0f} m² measured</div>',
                           unsafe_allow_html=True)
            time.sleep(0.55)
        frame_slot.empty()
    else:
        strip_slot.markdown(strip_html(len(graded)), unsafe_allow_html=True)
        chart_slot.line_chart({"PCI": scores}, height=190)

    c1, c2, c3 = st.columns(3)
    for col, k, v, u in ((c1, "Frames graded", f"{len(graded)}", f"1 per {every_s:g} s"),
                         (c2, "Mean PCI", f"{mean:.0f}", band(mean)[0]),
                         (c3, "Worst frame", f"{worst[3].pci:.0f}", f"at {worst[0]:.1f} s")):
        col.markdown(f'<div class="sr-stat"><div class="k">{k}</div>'
                     f'<div class="v">{v}<span class="u"> {u}</span></div></div>',
                     unsafe_allow_html=True)

    st.divider()
    st.markdown(f"#### Worst frame — {worst[0]:.1f} s")
    left, right = st.columns([1.55, 1], gap="large")
    t, img, dets, result = worst
    with left:
        st.image(draw(img, dets, names, road_roi(*img.size, top_fraction=top)),
                 use_container_width=True)
        st.markdown(f'<div class="sr-note">{len(dets)} detections</div>',
                    unsafe_allow_html=True)
    with right:
        score_card(result)
        breakdown(result, len(dets))
        rec = repair_card(result)
    forecast_section(rec)

    with st.expander(f"All {len(graded)} frames"):
        st.dataframe(
            [{"t (s)": f"{t:.1f}", "PCI": f"{r.pci:.0f}", "Rating": r.rating,
              "Boxes": len(d), "Surface": f"{r.inspected_area_m2:.0f} m²"}
             for t, _, d, r in graded], hide_index=True, use_container_width=True)
        st.caption(
            "Densities are per frame and never summed. The measured band is "
            "shallower than it looks — the sky cut-off stops the search at "
            "about 6.8 m on 16:9 footage, not at the 15 m the slider asks for "
            "— so at one sample a second the frames do not overlap, they leave "
            "gaps: 44.8 % of Yangizamon street fell inside a searched band on "
            "the first pass. Per-section grading needs a georeferenced "
            "chainage, which `smartroad.survey` now supplies; sampling every "
            "3.83 m instead of every second measures the whole street with "
            "fewer frames than sampling every 0.35 s would need.")

# ───────────────────────────────────────────────────────────────── footer

# ────────────────────────────────────────────────────────────── street survey
else:
    result, problem = street_survey(payload, gpx_payload,
                                    section_m=section_m, max_frames=max_frames)
    if problem:
        st.error(problem)
        st.stop()

    graded = result["graded"]
    cov, near, far = result["coverage"], *result["band"]
    if not graded:
        st.error("The track and the clip overlap, but no section could be graded.")
        st.stop()

    st.markdown("#### Condition along the street")
    st.markdown(chainage_strip(graded), unsafe_allow_html=True)

    covered = cov["coverage_fraction"]
    c1, c2, c3, c4 = st.columns(4)
    for col, k, v, u in (
            (c1, "Street length", f"{cov['span_m']:.0f}", "m"),
            (c2, "Measured", f"{covered * 100:.0f}", f"% · {cov['gap_m']:.0f} m unseen"),
            (c3, "Sections", f"{len(graded)}", f"{result['frames']} frames"),
            (c4, "Band", f"{near:.1f}–{far:.1f}", f"m · every {result['step']:.1f} m")):
        col.markdown(f'<div class="sr-stat"><div class="k">{k}</div>'
                     f'<div class="v">{v}<span class="u"> {u}</span></div></div>',
                     unsafe_allow_html=True)

    if result["truncated"]:
        st.warning(
            f"The frame budget stopped the survey {result['truncated']} frames "
            f"early, so it covers {cov['span_m']:.0f} m of the "
            f"{result['reachable_m']:.0f} m this clip and track reach. What was "
            f"surveyed is complete; the rest was never looked at. Raise the "
            f"budget to {result['frames'] + result['truncated']} to finish the "
            f"street.")
    if covered < 0.95:
        st.warning(
            f"Only {covered * 100:.0f}% of the surveyed span fell inside a "
            f"searched band. The gaps are unsurveyed road, not road known to be "
            f"sound.")

    st.markdown("##### What each section needs")
    rows, spend = [], 0.0
    for a in graded:
        rec = recommend(a)
        cost = rec.cost_units
        spend += (cost[0] + cost[1]) / 2 if cost else 0.0
        rows.append({
            "Section": f"{a.section.start_m:.0f}–{a.section.end_m:.0f} m",
            "PCI": f"{a.pci:.1f}",
            "Rating": a.rating,
            "Measured": f"{a.section.coverage_fraction * 100:.0f}%",
            "Treatment": rec.rung.uz_name or "—",
            "Cost": f"{cost[0]:.0f}–{cost[1]:.0f}" if cost else "—",
            "After": f"{rec.pci_after:.1f}",
        })
    st.dataframe(rows, hide_index=True, use_container_width=True)

    mean = sum(a.pci * a.section.length_m for a in graded) / \
        max(1e-9, sum(a.section.length_m for a in graded))
    below = sum(1 for a in graded if a.pci < PCI_REQUIRES_WORK)
    src = {k: sum(a.severity_source.get(k, 0) for a in graded)
           for k in ("measured", "assumed")}
    total_src = sum(src.values()) or 1
    d1, d2, d3 = st.columns(3)
    for col, k, v, u in (
            (d1, "Street PCI", f"{mean:.0f}", band(mean)[0]),
            (d2, "Budget", f"{spend:.0f}", "cost units"),
            (d3, "Severities measured", f"{src['measured'] / total_src * 100:.0f}",
             f"% of {total_src}")):
        col.markdown(f'<div class="sr-stat"><div class="k">{k}</div>'
                     f'<div class="v">{v}<span class="u"> {u}</span></div></div>',
                     unsafe_allow_html=True)
    st.markdown(
        f'<div class="sr-note">Street PCI is length-weighted, not a mean of '
        f'section scores — a 40 m stub must not weigh the same as a 300 m run. '
        f'{below} of {len(graded)} sections sit below PCI '
        f'{PCI_REQUIRES_WORK:.0f}, the condition Soataliyev\u2019s own planning '
        f'constraint does not allow a road to be left in.</div>',
        unsafe_allow_html=True)

    worst = min(graded, key=lambda a: a.pci)
    st.divider()
    st.markdown(f"#### Worst section — {worst.section.start_m:.0f}"
                f"–{worst.section.end_m:.0f} m")
    left, right = st.columns([1.55, 1], gap="large")
    with left:
        breakdown(worst, sum(q.detections for q in worst.quantities))
        st.markdown(
            f'<div class="sr-note">Graded from {len(worst.section)} frames over '
            f'{worst.inspected_area_m2:.0f} m\u00b2. Quantities are summed across '
            f'the section and divided by the area those frames actually looked '
            f'at, which is the density ASTM asks for — averaging the frames\u2019 '
            f'own PCIs would be wrong twice over, since PCI is not linear in '
            f'density and a frame that measured two metres would weigh the same '
            f'as one that measured twelve.</div>', unsafe_allow_html=True)
    with right:
        score_card(worst)
        rec = repair_card(worst)
    forecast_section(rec)

st.divider()
st.markdown('<div class="sr-partner"><b>Project partner —</b> '
            '<a href="https://github.com/BeEngineer-UZ">Raximjon Soataliyev</a>, road '
            'engineer and lecturer at Tashkent State Transport University. The ASTM '
            'D6433 framing this is built on is his, as is the hand-measured survey of '
            '1,810 m of Yangizamon street that every result is validated against.'
            '</div>', unsafe_allow_html=True)
st.markdown(f'<div class="sr-note" style="margin-top:.7rem">'
            f'<a href="{GITHUB_URL}">github.com/uzbtrust/smart-road</a> · '
            f'<a href="https://huggingface.co/{HF_REPO}">{HF_REPO}</a> · '
            f'running on <code>{pick_device()}</code></div>', unsafe_allow_html=True)
