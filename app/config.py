"""Paths and constants shared across the app."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
MASTER_CSV = DATA_DIR / "product_master.csv"
ARTWORK_DIR = DATA_DIR / "artworks"
OUTPUT_DIR = ROOT / "output"

# Runtime state (database, uploaded files, OCR cache, audit key). Safe to delete to reset the app.
STORE_DIR = Path(os.environ.get("ARTWORK_STORE", ROOT / "store"))
FILES_DIR = STORE_DIR / "files"
CACHE_DIR = STORE_DIR / "ocr_cache"
DB_PATH = STORE_DIR / "app.db"
AUDIT_KEY_PATH = STORE_DIR / "audit.key"

# Rule 4: the approval chain, in order.
APPROVAL_STEPS = ["design_lead", "brand_manager", "regulatory", "quality", "print_vendor"]
STEP_LABELS = {
    "design_lead": "Design lead",
    "brand_manager": "Brand manager",
    "regulatory": "Regulatory",
    "quality": "Quality",
    "print_vendor": "Print vendor",
    "designer": "Designer",
}
UPLOAD_ROLES = {"designer", "design_lead"}

for _d in (STORE_DIR, FILES_DIR, CACHE_DIR, OUTPUT_DIR):
    _d.mkdir(parents=True, exist_ok=True)
