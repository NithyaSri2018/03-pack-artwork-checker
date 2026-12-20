"""Check every artwork in data/artworks and write output/check_results.csv (+ a fuller JSON report).

Usage:  python scripts/run_batch.py [folder]
Only FAIL findings become rows in the CSV. REVIEW items ("a human must confirm") are kept in the JSON and the app.
An artwork with no FAIL findings gets one row with error_type NONE. A02_v2 is a revision and is checked too, but the
required 12 rows (A01-A12) are the numbered artworks.
"""
import csv
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.config import ARTWORK_DIR, OUTPUT_DIR  # noqa: E402
from app.extract import extract_image  # noqa: E402
from app.master import load_master  # noqa: E402
from app.rules import check_extraction  # noqa: E402


def artwork_id(path: Path) -> str:
    m = re.match(r"(A\d+(?:_v\d+)?)", path.stem)
    return m.group(1) if m else path.stem


def main():
    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else ARTWORK_DIR
    products = load_master()
    rows, full = [], {}
    for p in sorted(folder.glob("*.png")):
        aid = artwork_id(p)
        res = check_extraction(extract_image(p.read_bytes()), products)
        full[aid] = res
        fails = [f for f in res["findings"] if f["severity"] == "FAIL"]
        if not fails:
            rows.append((aid, "NONE", "No problems found by the automated check"))
        for f in fails:
            rows.append((aid, f["error_type"], f["detail"]))
        print(f"{aid:8s} {res['verdict']:7s} " + ", ".join(f["error_type"] for f in res["findings"]))
    numbered = [r for r in rows if re.fullmatch(r"A\d+", r[0])]
    with open(OUTPUT_DIR / "check_results.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["artwork", "error_type", "detail"])
        w.writerows(numbered)
    (OUTPUT_DIR / "check_results_full.json").write_text(json.dumps(full, indent=2), encoding="utf-8")
    print(f"\nWrote {len(numbered)} rows to {OUTPUT_DIR / 'check_results.csv'}")


if __name__ == "__main__":
    main()
