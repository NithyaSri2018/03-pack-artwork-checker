# BUILD_LOG

## What I built
A FastAPI + SQLite + plain-JS web app. Upload an artwork image -> an automated check says what is wrong and where, citing
the rule -> the version enters a five-step human approval chain -> everything is recorded in a tamper-evident history.

## How the checking works, and what is AI vs fixed rules

| Stage | Method | Why |
|---|---|---|
| 1. Read the image | **Machine learning (local OCR model)** plus pixel measurement of text height | Reading pixels is the one job rules cannot do. It only returns text, positions and sizes; it never decides pass/fail. |
| 2. Parse into fields | Fixed, tolerant regexes and fuzzy matching | OCR is noisy ("Pllgrim", "Ralgad", dropped spaces); parsing is written to survive that. |
| 3. Decide | **Fixed rules only** (`app/rules.py`) | A "safe to print" verdict must be repeatable, explainable and tied to a rule number. The same image always gives the same findings; there is nothing to hallucinate. |
| 4. Approval workflow, permissions, history | **Fixed code only** | Rule 4 is a state machine and must be exact. |

No generative model is used at runtime. I had no API key available, and I judged that a deterministic engine reading
OCR output was the safer design for a compliance check: every finding is reproducible and auditable. The honest cost
is in "Known limits" below (paraphrased claims, very small print). A vision-LLM could replace stage 1 or add a
second opinion for claim paraphrases; the `extract` -> `parse` -> `rules` split was built so that swap touches one file.

Severities: **FAIL** = a rule is broken (goes in the CSV). **REVIEW** = the machine cannot decide and a human must
look (e.g. an MRP printed too small to read, a claim that may be a rewording). REVIEW items are shown in the app and
the JSON, not in the CSV, so they do not count as false alarms.

## Results on the 13 supplied artworks
I read all 13 images by eye first and wrote down what is wrong, then checked the tool against that list
(`tests/test_checks.py::EXPECTED`). The tool matches on every artwork: nothing missed, no false alarms on A01, A08, A12, A02_v2.

| Artwork | Problems found |
|---|---|
| A01, A08, A12, A02_v2 | none |
| A02 | MRP Rs 499, master says 449 (fixed in A02_v2) |
| A03 | net quantity missing |
| A04 | "Cures hair fall..." (3.2), "100% guaranteed results" (3.3) |
| A05 | ingredient Ascorbyl Glucoside missing |
| A06 | batch number and expiry missing |
| A07 | "Niacinamde" in product name and ingredients, heading "DIRECTONS" |
| A09 | net quantity "200 g", master says 200 ml |
| A10 | manufacturer name/address, licence number, customer care missing |
| A11 | MRP printed far smaller than ingredient text (2.1); "Inclusive of all taxes" absent. Amount too small to read, so it is flagged for human confirmation instead of guessed |

**Unseen artworks.** I also rendered artworks in a different font and layout that the tool had never seen: a correct
one passed with no findings, and seeded problems (wrong MRP, "treats/heals" and "instant results" claims, swapped
ingredient order, missing expiry and net quantity, tiny MRP, misspelt heading) were all caught. This is a small
check, not proof of broad generalisation.

## Approval workflow and trust
* Order: Design lead -> Brand manager -> Regulatory -> Quality -> Print vendor. READY_TO_PRINT only after all five humans approve.
* Rejection requires a comment and ends that version. A new upload is a new version and restarts at step 1;
  a version still in review is superseded by it. Only one version is ever READY_TO_PRINT (a newer one superseding it only once fully approved).
* The uploader cannot approve their own version; only the role whose turn it is can act; enforced on the server and tested.
* **History cannot be quietly changed.** State is never stored, only derived by replaying an append-only event log.
  Each event carries an HMAC-SHA256 over its content and the previous event's hash, so editing, deleting, inserting or
  reordering any event breaks the chain at a known position. SQLite triggers also refuse UPDATE/DELETE. Uploaded files are hashed
  at upload and re-checked, so swapping an image after approval is detected. `Verify history integrity` runs all of this.
* Timings: each decision records how long its step took (from when it became that role's turn); the app also shows who an artwork
  is waiting on and for how long, and total upload-to-ready time.
* If someone approves while automated problems are open, it is allowed (humans decide) but recorded in the history.

## Known limits (please read)
* **Very small print.** Below about 6px text height the OCR cannot read reliably, and neither can a person. The tool reports the
  size problem and asks a human to confirm the value; it does not guess. Normal-size small print (the legal footer) is handled.
* **Claim wording (rule 3.1).** "Says the same thing in different words" is approximated with text similarity. Close rewordings pass or
  go to REVIEW; a true paraphrase with little word overlap would be reported as not approved. Banned medical/absolute words are exact and do not depend on this.
* **Layout assumption.** Two panels side by side (front left, back right), as in the supplied files. Single-panel or rotated artwork is not handled.
* **Spelling (rule 2.2)** is checked for the product name, ingredient names and section headings against the master/known headings, not for free text such as directions.
* "MRP Rs X" format is not enforced beyond an MRP label with an amount; "Inclusive of all taxes" must be within about 40px of the MRP line.
* **Login is a demo.** You pick a seeded user; there are no passwords, and images/reports can be fetched without a session. Real use would need SSO.
* **Audit key.** The HMAC key sits next to the database (`store/audit.key`). It stops anyone who can only edit the DB file, but not someone
  with both. For stronger guarantees, record the "head seal" shown by Verify somewhere outside the server.
* I tested the UI logic through the API and a JavaScript syntax check, not by clicking through it in a browser. Treat the visual layout as unreviewed.
* OCR speed: roughly 10-30 s per new image on CPU (cached afterwards).
