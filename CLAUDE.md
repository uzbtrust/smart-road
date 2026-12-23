# Smart Road — context for a new session

Automated ASTM D6433 Pavement Condition Index from smartphone video, built for
Yangizamon Street, Tashkent, with Prof. R. Soataliyev (TSTU). The working copy
was archived and deleted on 2026-12-23; `docs/RESTORE.md` puts it back.

The private repo `uzbtrust/smart-road-private` holds `notes/HANDOFF.md`,
`notes/STATE.md` and the earlier sessions' memory notes. Read those first
when the work touches the paper, the professor, the survey team or the data.

## Layout

| Path | What |
|---|---|
| `smartroad/pci/` | ASTM engine; `from_detections.py` turns boxes into ASTM quantities |
| `smartroad/geometry/ipm.py` | pinhole camera over a flat road |
| `smartroad/measure/width.py` | crack width → L/M/H severity |
| `smartroad/survey/` | video frames, GPS chainage, sections, coverage |
| `smartroad/repair/`, `smartroad/forecast/` | treatment ladder, plan, deterioration |
| `tools/section_baseline.py` | full street run, compared with the hand survey |
| `tools/street_plan.py` | per-section treatment and budget |
| `DATA/build_manifests.py`, `DATA/manifests/` | dataset manifests; `--check` detects raw-data drift |
| `DATA/docs/` | measured findings (training, coverage, why PCI reads high) |
| `app.py` | Streamlit app: photograph, drive video, street survey |
| `reports/baselines/` | stored runs to compare against |

## Facts that cost time to rediscover

- **Inference must use `classes=range(8)`.** The checkpoint head has 10
  outputs; classes 8 and 9 were declared but never trained.
- **Camera height 1.70 m is measured** (phone; the Ford rig is 2.85 m).
- **The searched band is 3.0–6.83 m**, not the 15 m the slider asks for: the
  sky cut-off at 0.45 stops it. Use `sections.effective_band()`.
- **Sample frames by distance (`every_m=3.83`), not time.** One frame per
  second covered 44.8 % of the street.
- **Frame-to-GPS sync uses the video's mvhd creation time.** A re-encoded clip
  loses it and cannot be placed on the road.
- **The reverse pass starts at the far end of the street**: reverse its
  sections before comparing with the hand survey.
- **ASTM curves are in inch-pound units.** Linear densities must be divided
  by 3.28 before lookup; `from_survey.imperial_density()` does it.
- **Never spawn a subprocess from a Streamlit worker thread on macOS** after
  Metal is up: it segfaults. `frames.py` parses mvhd directly for this reason.
- **The HF Space reports RUNNING even when the app has crashed.** Open the page.

## Measured state (2026-10)

- Detector YOLO11-L @ 640: validation mAP50 0.657, mAP50-95 0.401.
- Street, full coverage, measured severity: automated PCI 79.5 (A) and 72.4
  (B) against hand-survey 54.3 and 36.5. Every section rated too high.
- Cause, by class: block cracking has 59 training boxes (6 and 4 detections on
  the street); alligator cracking and patching transfer poorly (1–3 % of field
  density despite good validation scores). Details: `DATA/docs/WHY_PCI_READS_HIGH.md`.
- Severity from width: 63 % (A) / 76 % (B) measurable at 1280×720; 4K raises
  it from 57 % to 80 % of width-graded cracks.

## Open work

1. Bounding boxes for block and alligator cracking on the QOPLAMA images
   (100 block-cracking images, 60 from Tashkent), then retrain.
2. A time-stamped GPS track for the 4K passes IMG_9769/9770 (survey team).
3. Expert check of width-based severity: the sheet is in the private repo
   under `overlay/professor_session/`.
4. Readers for the `attain_tehran` and `svrdd_streetview` manifests.

## Conventions

- Tests: `.venv/bin/python -m pytest -q`; keep them green.
- User-facing replies are in Uzbek; code, comments and commits in English.
- Commit messages explain why, in prose.
