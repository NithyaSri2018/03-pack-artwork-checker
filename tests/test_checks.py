"""The automated check against the 13 supplied artworks, and the rule helpers."""
import re
from pathlib import Path

import pytest

from app.config import ARTWORK_DIR
from app.extract import extract_image
from app.master import load_master
from app.rules import banned_hits, check_extraction, claim_similarity, split_ingredients

PRODUCTS = load_master()

# What is genuinely wrong in each artwork (read off the images by eye).
EXPECTED = {
    "A01": set(),
    "A02": {"MRP_MISMATCH"},
    "A02_v2": set(),
    "A03": {"NET_QTY_MISSING"},
    "A04": {"CLAIM_MEDICAL_WORD", "CLAIM_ABSOLUTE_WORD"},
    "A05": {"INGREDIENT_MISSING"},
    "A06": {"BATCH_NO_MISSING", "EXPIRY_MISSING"},
    "A07": {"SPELLING_ERROR_PRODUCT_NAME", "SPELLING_ERROR_INGREDIENT", "SPELLING_ERROR_HEADING"},
    "A08": set(),
    "A09": {"NET_QTY_MISMATCH"},
    "A10": {"MANUFACTURER_MISSING", "MFG_LICENCE_MISSING", "CUSTOMER_CARE_MISSING"},
    "A11": {"TAX_STATEMENT_MISSING", "MRP_TOO_SMALL"},
    "A12": set(),
}


@pytest.mark.parametrize("path", sorted(ARTWORK_DIR.glob("*.png")), ids=lambda p: p.stem[:6])
def test_artwork(path: Path):
    aid = re.match(r"(A\d+(?:_v\d+)?)", path.stem).group(1)
    res = check_extraction(extract_image(path.read_bytes()), PRODUCTS)
    got = {f["error_type"] for f in res["findings"] if f["severity"] == "FAIL"}
    assert got == EXPECTED[aid], res["findings"]
    for f in res["findings"]:  # every finding must name its rule
        assert re.match(r"Rule \d+\.\d+:", f["detail"])
        assert f["rule"] in f["detail"]


def test_banned_words_survive_lost_spaces():
    assert banned_hits("Cures hair fall in 2 weeks")[0]
    assert banned_hits("Cureshairfall in2weeks")[0]            # OCR dropped the spaces
    assert banned_hits("100%guaranteedresults")[1]
    assert not banned_hits("Healthy looking skin, secure cap")[0]  # not medical claims
    assert not banned_hits("Brightens dull skin")[0]
    assert banned_hits("clinically proven", approved_text="clinically proven")[0] == []  # allowed when approved


def test_split_ingredients_keeps_parentheses():
    got = split_ingredients("Aqua, Vitis Vinifera (Red Vine) Extract, Biotin.")
    assert got == ["Aqua", "Vitis Vinifera (Red Vine) Extract", "Biotin"]


def test_claim_similarity():
    assert claim_similarity("Boosts radiance", "Boosts radiance") > 0.99
    assert claim_similarity("Reduces hair breakage", "Reduces hair breakage") > 0.99
    assert claim_similarity("Cures hair fall in 2 weeks", "Reduces hair fall due to breakage") < 0.85
