# Restoring the project on a new machine

The working copy was deleted after everything was archived on 2026-12-23.
Nothing lives only on one laptop any more. This file says where each part
is and how to put the full working tree back, byte for byte.

## Where everything is

| Part | Where | Visibility |
|---|---|---|
| Code, tests, tools, public docs, small samples | `github.com/uzbtrust/smart-road` | public (cited by the paper and the site) |
| Paper drafts, professor session, survey sources, co-author files, notes | `github.com/uzbtrust/smart-road-private` | private |
| Survey videos (4K and iPhone passes), field archive, QOPLAMA dataset | `huggingface.co/datasets/uzbtrust/smart-road-data` | private |
| Trained weights (4 checkpoints) | `huggingface.co/uzbtrust/smart-road-pci-yolo11` | public |
| Demo app | `huggingface.co/spaces/uzbtrust/smart-road` | public |
| Site | Vercel project `site`, served at `smart-road-pci.vercel.app` | public |

The private repo and the private dataset are laid out as an **overlay**: every
file sits at the path it had in the working tree. Restoring is cloning the
public repo and copying the other two on top of it.

## Restore, step by step

```bash
# 1. Code
git clone https://github.com/uzbtrust/smart-road.git "Smart Road"
cd "Smart Road"

# 2. Private overlay (small files)
git clone https://github.com/uzbtrust/smart-road-private.git ../smart-road-private
rsync -a ../smart-road-private/overlay/ ./

# 3. Environment
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# 4. Large private data (6.3 GB). Needs HF_TOKEN with read access.
.venv/bin/python - <<'PY'
import os
from huggingface_hub import snapshot_download
snapshot_download("uzbtrust/smart-road-data", repo_type="dataset",
                  local_dir=".", token=os.environ["HF_TOKEN"])
PY

# 5. Unpack the QOPLAMA dataset where the code expects it
mkdir -p DATA/raw/qoplama_tashkent
unzip -q QOPLAMA.zip -d DATA/raw/qoplama_tashkent
python DATA/build_manifests.py --check      # must report "identical"

# 6. Weights (the app also fetches them on first use)
.venv/bin/python scripts/download_models.py

# 7. Check
.venv/bin/python -m pytest -q               # 450+ passed
```

`MANIFEST.sha256` in the private repo lists every archived file with its
checksum, so a restore can be verified rather than trusted:

```bash
shasum -a 256 -c ../smart-road-private/MANIFEST.sha256
```

## Deploying

| Target | Command | Notes |
|---|---|---|
| HF Space | `zsh -ic '.venv/bin/python deploy/push_space.py'` | reads `HF_TOKEN` from `~/.zshrc`; open the page after deploying, the Space reports RUNNING even when the app is dead |
| Site | `cd deploy/site && vercel deploy --prod` | Vercel project `site` |

## Things a new session needs to know

See `CLAUDE.md` at the repository root.
