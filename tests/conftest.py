import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Use a throw-away store so tests never touch real data; reuse the OCR cache so tests are fast.
_tmp = Path(tempfile.mkdtemp(prefix="artwork_test_"))
os.environ["ARTWORK_STORE"] = str(_tmp)
if (ROOT / "store" / "ocr_cache").exists():
    shutil.copytree(ROOT / "store" / "ocr_cache", _tmp / "ocr_cache")
