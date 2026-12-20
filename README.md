# Pack artwork checker and version tracker

Checks a pack artwork against the product master and the labelling rules in minutes, then tracks its versions through
the five-step human approval chain with a tamper-evident history.

## Run it

```
pip install -r requirements.txt
python run.py                      # then open http://localhost:8000
```
The first check downloads nothing; OCR models ship inside the `rapidocr_onnxruntime` package. A check takes roughly
10-30 seconds on a laptop CPU the first time an image is seen (results are cached by image hash afterwards).

* **Produce the required CSV for A01-A12:** `python scripts/run_batch.py` -> `output/check_results.csv`
  (REVIEW items and the full detail are in `output/check_results_full.json`).
* **Tests:** `python -m pytest -q tests` (22 tests: all 13 artworks, banned-word handling, the full review flow,
  permissions, supersession, tamper detection).
* **Reset all data:** stop the app and delete the `store/` folder (the database, uploads and audit key live there).

## Using the app

Pick who you are in the top-right dropdown (demo users, one per role). The server enforces roles; the UI only shows state.

| Role | Can do |
|---|---|
| Designer, Design lead | Upload a new artwork or a new version |
| Design lead -> Brand manager -> Regulatory -> Quality -> Print vendor | Approve or reject, **only** when it is their step. Rejection needs a comment |

* **Upload & submit for review** saves a version, runs the automated check, and starts the approval chain at step 1.
* **Check only** runs the same check without saving anything (good for a quick look at any file).
* Hover a finding to see where it is on the image. Every finding names its rule (`Rule 1.3`, ...).
* **Verify history integrity** recomputes the audit chain and re-hashes every uploaded file.
* Per artwork: download the check report as CSV (`artwork,error_type,detail`) or JSON.

Artwork ID: taken from the filename (`A02_v2_...` -> `A02`), or from the product, or typed in. Same ID = next version.

## Layout

```
app/extract.py   read the image: OCR lines + pixel-measured text height          (no decisions)
app/parse.py     turn lines into fields (net qty, MRP, batch, ingredients, ...)   (no decisions)
app/rules.py     deterministic rule engine, one finding per problem, each citing its rule
app/workflow.py  approval state machine, derived only from the event log
app/audit.py     append-only HMAC hash chain + verification
app/main.py      FastAPI endpoints;  app/static/  the web UI
scripts/run_batch.py   writes output/check_results.csv
```
See `BUILD_LOG.md` for the design reasoning, accuracy and known limits.
