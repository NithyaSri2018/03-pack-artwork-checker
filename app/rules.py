"""Step 3 of a check: DECIDE. Pure, deterministic rules keyed to data/rules.md. No AI is involved in any verdict.

Every finding carries the rule number it relates to (in `rule` and at the start of `detail`), a severity
(FAIL = a rule is broken; REVIEW = a human must look, the machine cannot decide) and, where possible, the panel and
bounding box on the image so the UI can point at it.
"""
import re
import statistics
from typing import Dict, List, Optional

from .master import Product
from .parse import CANONICAL_HEADINGS, QTY_RE, parse_artwork, parse_number, _unit
from .textutil import norm, plain, ratio, strip_bullet

MEDICAL_RE = re.compile(
    r"\b(cure[sd]?|curing|treat(?:s|ed|ing|ment|ments)?|heal(?:s|ed|ing)?|prevent(?:s|ed|ing|ion)?|diseases?|medicines?|medicinal|clinically\s+proven)\b",
    re.I,
)
ABSOLUTE_RE = re.compile(r"(100\s*%|\bguarantee[sd]?\b|\bpermanent(?:ly)?\b|\binstant(?:ly)?\s+results?\b|\bmiracle\b)", re.I)
STOP_WORDS = {"a", "an", "the", "and", "for", "of", "to", "with", "your", "skin", "formula"}
ILLEGIBLE_CAP_PX = 6.0   # below this the glyphs are too small for anyone (or any OCR) to read reliably
SIZE_TOLERANCE = 0.9     # MRP / net quantity must be >= 90% of the ingredient text height (pixel rounding allowance)


def _f(rule, etype, detail, line=None, panel=None, severity="FAIL"):
    return {
        "rule": rule,
        "error_type": etype,
        "severity": severity,
        "detail": f"Rule {rule}: {detail}",
        "panel": line["panel"] if line else panel,
        "bbox": line["bbox"] if line else None,
    }


_COMPACT_MEDICAL = re.compile(r"(cure[sd]?|curing|treat(?:s|ed|ing|ment)?|heal(?:s|ed|ing)?|prevent(?:s|ed|ing|ion)?|disease|medicine|medicinal|clinicallyproven)")
_COMPACT_SAFE = re.compile(r"(secure|procure|obscure|manicure|pedicure|accurate|health|heated|wheal|cured?by)")
_COMPACT_ABSOLUTE = re.compile(r"(100%|guarantee[sd]?|permanent(?:ly)?|instant(?:ly)?results?|miracle)")


def banned_hits(text: str, approved_text: str = ""):
    """(medical_hits, absolute_hits). Uses word boundaries when the OCR kept the spaces; when it did not
    ('Cureshairfall'), falls back to a guarded substring search so the claim is not missed."""
    med = [m.group(0) for m in MEDICAL_RE.finditer(text)]
    absol = [m.group(0) for m in ABSOLUTE_RE.finditer(text)]
    if len(text) > 10 and text.count(" ") / len(text) < 0.08:  # spacing was lost by OCR
        compact = re.sub(r"\s+", "", text.lower())
        safe = _COMPACT_SAFE.sub("", compact)
        med += [m.group(0) for m in _COMPACT_MEDICAL.finditer(safe)]
        absol += [m.group(0) for m in _COMPACT_ABSOLUTE.finditer(compact)]
    def _uniq(words):  # keep the first (best-spaced) spelling of each word
        seen = {}
        for w in words:
            seen.setdefault(re.sub(r"\s+", "", w.lower()), w)
        return list(seen.values())

    absol, med = _uniq(absol), _uniq(med)
    approved_compact = re.sub(r"\s+", "", approved_text.lower())
    med = [w for w in dict.fromkeys(med) if re.sub(r"\s+", "", w.lower()) not in approved_compact]
    return med, list(dict.fromkeys(absol))


def split_ingredients(text: str) -> List[str]:
    items, depth, cur = [], 0, ""
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        if ch in ",;" and depth == 0:
            items.append(cur)
            cur = ""
        else:
            cur += ch
    items.append(cur)
    return [i.strip().rstrip(".").strip() for i in items if i.strip().rstrip(".").strip()]


def _tokens(s: str):
    return {w[:6] for w in re.findall(r"[a-z]+", s.lower()) if w not in STOP_WORDS}


def claim_similarity(claim: str, approved: str) -> float:
    a, b = _tokens(claim), _tokens(approved)
    jac = len(a & b) / len(a | b) if a | b else 0.0
    return max(ratio(norm(claim), norm(approved)), jac)


def match_product(parsed: dict, products: List[Product]) -> Optional[tuple]:
    """Pick the master product this artwork is most likely for (name similarity + ingredient overlap)."""
    name = parsed.get("product_name") or ""
    found_ing = {norm(i) for i in split_ingredients(parsed["ingredients_text"])}
    best = None
    for p in products:
        name_r = ratio(norm(name), norm(p.name)) if name else 0.0
        exp = {norm(i) for i in p.ingredients}
        ing_r = len(found_ing & exp) / len(found_ing | exp) if found_ing | exp else 0.0
        score = 0.6 * name_r + 0.4 * ing_r
        if best is None or score > best[0]:
            best = (score, name_r, p)
    return best if best and best[0] >= 0.5 else None


def check_parsed(parsed: dict, products: List[Product]) -> Dict:
    F: List[dict] = []
    lines = parsed["lines"]

    # ------------------------------------------------------------------ product identity (1.1, 2.2)
    match = match_product(parsed, products)
    product = match[2] if match else None
    name = parsed.get("product_name")
    name_line = parsed["product_name_lines"][0] if parsed.get("product_name_lines") else None
    if not name:
        F.append(_f("1.1", "PRODUCT_NAME_MISSING", "No product name could be found on the front panel.", panel="front"))
    if product is None:
        F.append(_f("1.1", "UNKNOWN_PRODUCT",
                    f"Product '{name or '?'}' does not match any product in the product master, so name, quantity, MRP, "
                    "ingredients and claims cannot be verified. A human must check these.", line=name_line, panel="front"))
    elif name and norm(name) != norm(product.name):
        r = ratio(norm(name), norm(product.name))
        if r >= 0.9:
            F.append(_f("2.2", "SPELLING_ERROR_PRODUCT_NAME", f"Product name is misspelt: {_word_diff(name, product.name)} (master: '{product.name}').", line=name_line))
        else:
            F.append(_f("1.1", "PRODUCT_NAME_MISMATCH", f"Product name is printed as '{name}' but the product master says '{product.name}'.", line=name_line))

    # ------------------------------------------------------------------ net quantity (1.2, 2.1)
    qtys = [q for q in (parsed["front_qty"], parsed["back_qty"]) if q]
    if not qtys:
        F.append(_f("1.2", "NET_QTY_MISSING", "No net quantity (number plus unit) appears on the front or back panel.", line=parsed.get("net_label_line"), panel="back"))
    elif product:
        m = QTY_RE.fullmatch(product.net_quantity)
        want = (float(m.group(1)), _unit(m.group(2)))
        wrong = {}
        for q in qtys:
            if (q["value"], q["unit"]) != want:
                wrong.setdefault((q["value"], q["unit"]), []).append(q)
        for (v, u), qs in wrong.items():
            where = " and ".join(sorted({q["line"]["panel"] for q in qs}))
            F.append(_f("1.2", "NET_QTY_MISMATCH",
                        f"Net quantity is printed as '{qs[0]['text'].strip()}' ({where}) but the product master says '{product.net_quantity}'.", line=qs[0]["line"]))

    # ------------------------------------------------------------------ MRP (1.3, 1.4, 2.1)
    mrp = parsed["mrp"]
    ing_caps = [l["cap_h"] for l in parsed["ingredient_lines"] if l.get("cap_h")]
    ing_cap = statistics.median(ing_caps) if ing_caps else None
    mrp_cap = mrp["line"].get("cap_h") if mrp else None
    mrp_illegible = bool(mrp and mrp_cap is not None and mrp_cap < ILLEGIBLE_CAP_PX)
    if not mrp:
        F.append(_f("1.3", "MRP_MISSING", "No 'MRP Rs X' declaration found.", panel="back"))
    else:
        if mrp_illegible:
            F.append(_f("1.3", "MRP_UNVERIFIABLE", f"The MRP is printed so small (about {mrp_cap:.0f}px) that its value cannot be read "
                        "automatically. A human must confirm the amount.", line=mrp["line"], severity="REVIEW"))
        elif mrp["value"] is None:
            F.append(_f("1.3", "MRP_VALUE_MISSING", "'MRP' is present but no amount follows it.", line=mrp["line"]))
        elif product and abs(mrp["value"] - product.mrp) > 0.005:
            F.append(_f("1.3", "MRP_MISMATCH", f"MRP is printed as Rs {mrp['value']:g} but the product master says Rs {product.mrp:g}.", line=mrp["line"]))
        if parsed["tax_line"] is None:
            F.append(_f("1.4", "TAX_STATEMENT_MISSING", "'Inclusive of all taxes' is not shown next to the MRP.", line=mrp["line"]))
    if not mrp and parsed["tax_line"] is None:
        F.append(_f("1.4", "TAX_STATEMENT_MISSING", "'Inclusive of all taxes' is not shown.", panel="back"))

    if ing_cap:
        need = SIZE_TOLERANCE * ing_cap
        if mrp and mrp_cap is not None and mrp_cap < need:
            F.append(_f("2.1", "MRP_TOO_SMALL", f"MRP text is smaller than the ingredient list text (text height {mrp_cap:.0f}px vs {ing_cap:.0f}px).", line=mrp["line"]))
        caps = [(q["line"], q["line"].get("cap_h")) for q in qtys if q["line"].get("cap_h")]
        if caps and max(c for _, c in caps) < need:
            ln, c = max(caps, key=lambda x: x[1])
            F.append(_f("2.1", "NET_QTY_TOO_SMALL", f"Net quantity text is smaller than the ingredient list text (text height {c:.0f}px vs {ing_cap:.0f}px).", line=ln))

    # ------------------------------------------------------------------ batch, dates (1.5-1.7)
    if not parsed["batch"]:
        F.append(_f("1.5", "BATCH_NO_MISSING", "No 'Batch No.' with a batch number found.", line=parsed["batch_label"]["line"] if parsed["batch_label"] else None, panel="back"))
    if not parsed["mfg_date"]:
        F.append(_f("1.6", "MFG_DATE_MISSING", "No manufacturing date (month and year) found.", panel="back"))
    if not parsed["expiry"]:
        F.append(_f("1.7", "EXPIRY_MISSING", "No 'Use before' / 'Expiry' date (month and year) found.", panel="back"))
    elif parsed["mfg_date"]:
        a, b = _month_year(parsed["mfg_date"]["value"]), _month_year(parsed["expiry"]["value"])
        if a and b and b <= a:
            F.append(_f("1.7", "EXPIRY_BEFORE_MFG", f"Expiry ({parsed['expiry']['value']}) is not after the manufacturing date ({parsed['mfg_date']['value']}).", line=parsed["expiry"]["line"]))

    # ------------------------------------------------------------------ manufacturer, licence, care (1.8-1.10)
    mf = parsed["manufacturer"]
    if not mf:
        F.append(_f("1.8", "MANUFACTURER_MISSING", "Manufacturer name and address are missing (a 'Marketed by' line is not a manufacturer).", panel="back"))
    else:
        body = re.sub(r"^.*?(by|manufacturer)\W*", "", mf["text"], count=1, flags=re.I)
        if len(re.findall(r"[A-Za-z]{3,}", body)) < 2:
            F.append(_f("1.8", "MANUFACTURER_NAME_MISSING", "Manufacturer name is missing.", line=mf["line"]))
        elif body.count(",") < 2:
            F.append(_f("1.8", "MANUFACTURER_ADDRESS_INCOMPLETE", "Manufacturer address is incomplete.", line=mf["line"]))
        if not re.search(r"\b\d{6}\b", mf["text"]):
            F.append(_f("1.8", "MANUFACTURER_PIN_MISSING", "Manufacturer address has no 6-digit PIN code.", line=mf["line"]))
    if not parsed["licence"]:
        F.append(_f("1.9", "MFG_LICENCE_MISSING", "No manufacturing licence number found.", line=parsed["licence_label"]["line"] if parsed["licence_label"] else None, panel="back"))
    cc = parsed["customer_care"]
    if not cc:
        F.append(_f("1.10", "CUSTOMER_CARE_MISSING", "No customer care details (email or phone) found.", panel="back"))
    elif not (cc["email"] or cc["phone"]):
        F.append(_f("1.10", "CUSTOMER_CARE_INCOMPLETE", "Customer care line has neither an email nor a phone number.", line=cc["line"]))

    # ------------------------------------------------------------------ ingredients (1.11, 2.2)
    if not parsed["ingredients_text"]:
        F.append(_f("1.11", "INGREDIENT_LIST_MISSING", "No ingredient list found.", panel="back"))
    elif product:
        F += _check_ingredients(parsed, product)

    # ------------------------------------------------------------------ directions & cautions (1.12), headings (2.2)
    if not parsed["has_directions"]:
        F.append(_f("1.12", "DIRECTIONS_MISSING", "No directions for use found.", panel="back"))
    if not parsed["has_caution"]:
        F.append(_f("1.12", "CAUTION_MISSING", "No cautions found.", panel="back"))
    for h in parsed["headings"]:
        if h["key"].startswith("other") or h.get("inline"):
            continue
        shown = re.sub(r"[^A-Z ]", "", h["text"].upper()).strip()
        accepted = CANONICAL_HEADINGS[h["key"]]
        if norm(shown) not in {norm(a) for a in accepted}:
            F.append(_f("2.2", "SPELLING_ERROR_HEADING", f"Section heading '{h['text']}' is misspelt; it should read '{accepted[0]}'.", line=h["line"]))

    # ------------------------------------------------------------------ claims (3.1-3.3)
    F += _check_claims(parsed, product)

    order = {"FAIL": 0, "REVIEW": 1}
    F.sort(key=lambda f: (order[f["severity"]], [int(x) for x in f["rule"].split(".")]))
    fails = [f for f in F if f["severity"] == "FAIL"]
    verdict = "FAIL" if fails else ("REVIEW" if F else "PASS")
    return {
        "verdict": verdict,
        "product_code": product.code if product else None,
        "product_name": product.name if product else None,
        "detected_name": name,
        "findings": F,
    }


def _word_diff(printed: str, expected: str) -> str:
    """Quote only the words that differ, so OCR noise elsewhere in the line is not reported as the problem."""
    a, b = printed.split(), expected.split()
    pairs = [(x, y) for x, y in zip(a, b) if norm(x) != norm(y)] if len(a) == len(b) else []
    if not pairs:
        return f"printed as '{printed}'"
    return ", ".join(f"'{x}' should be '{y}'" for x, y in pairs)


def _month_year(s: str):
    m = re.match(r"(\d{1,2})\s*[/\-.]\s*(\d{2,4})", s)
    if m:
        y = int(m.group(2))
        return (y + 2000 if y < 100 else y, int(m.group(1)))
    return None


def _check_ingredients(parsed: dict, product: Product) -> List[dict]:
    F = []
    exp = product.ingredients
    found = split_ingredients(parsed["ingredients_text"])
    line = parsed["ingredient_lines"][0] if parsed["ingredient_lines"] else None
    used, pos = set(), {}
    for e in exp:  # exact (OCR-tolerant) matches first
        for i, f in enumerate(found):
            if i not in used and norm(f) == norm(e):
                used.add(i)
                pos[e] = i
                break
    for e in exp:  # then near-misses = misspellings
        if e in pos:
            continue
        cands = [(ratio(norm(found[i]), norm(e)), i) for i in range(len(found)) if i not in used]
        if cands and max(cands)[0] >= 0.8:
            _, i = max(cands)
            used.add(i)
            pos[e] = i
            F.append(_f("2.2", "SPELLING_ERROR_INGREDIENT", f"Ingredient is printed as '{found[i]}' but should be '{e}'.", line=line))
    for e in exp:
        if e not in pos:
            F.append(_f("1.11", "INGREDIENT_MISSING", f"Ingredient '{e}' from the product master is missing from the ingredient list.", line=line))
    for i, f in enumerate(found):
        if i not in used:
            F.append(_f("1.11", "INGREDIENT_EXTRA", f"Ingredient '{f}' is not in the product master for {product.name}.", line=line))
    idx = [pos[e] for e in exp if e in pos]
    if idx != sorted(idx):
        listed = [found[pos[e]] for e in sorted((e for e in exp if e in pos), key=lambda e: pos[e])]
        F.append(_f("1.11", "INGREDIENT_ORDER_WRONG", "Ingredients are not in the order given in the product master. Printed order: " + "; ".join(listed) + ".", line=line))
    return F


def _check_claims(parsed: dict, product: Optional[Product]) -> List[dict]:
    F = []
    body = list(parsed["front_body"])
    if product:  # drop the variant line ("with Biotin & Castor Oil") - it is not a claim
        body = [l for l in body if ratio(norm(l["text"]), norm(product.variant)) < 0.75]
    approved = product.claims if product else []
    seen = set()
    for l in body:
        claim = strip_bullet(l["text"])
        if len(re.findall(r"[A-Za-z]{2,}", claim)) < 1 or norm(claim) in seen:
            continue
        seen.add(norm(claim))
        approved_text = " | ".join(approved).lower()
        med, absol = banned_hits(claim, approved_text)
        if med:
            F.append(_f("3.2", "CLAIM_MEDICAL_WORD", f"Claim '{claim}' uses medical/therapeutic wording ({', '.join(med)}), which is never allowed. It is also not an approved claim.", line=l))
        if absol:
            F.append(_f("3.3", "CLAIM_ABSOLUTE_WORD", f"Claim '{claim}' uses absolute/guarantee wording ({', '.join(absol)}), which is never allowed. It is also not an approved claim.", line=l))
        if med or absol or not product:
            continue
        best = max(approved, key=lambda a: claim_similarity(claim, a))
        sim = claim_similarity(claim, best)
        if sim >= 0.85:
            continue
        if sim >= 0.5:
            F.append(_f("3.1", "CLAIM_NEEDS_REVIEW", f"Claim '{claim}' is not worded exactly like an approved claim; it may be a rewording of '{best}'. A human must confirm it says the same thing.", line=l, severity="REVIEW"))
        else:
            F.append(_f("3.1", "CLAIM_NOT_APPROVED", f"Claim '{claim}' is not in the approved claims for {product.name}.", line=l))
    # banned words hiding in directions / cautions
    for label, txt in (("directions", parsed["directions_text"]), ("cautions", parsed["caution_text"])):
        for rx, rule, et in ((MEDICAL_RE, "3.2", "CLAIM_MEDICAL_WORD"), (ABSOLUTE_RE, "3.3", "CLAIM_ABSOLUTE_WORD")):
            for m in rx.finditer(txt):
                F.append(_f(rule, et, f"The {label} text contains disallowed wording '{m.group(0)}'.", panel="back"))
    return F


def check_extraction(extraction: dict, products: List[Product]) -> Dict:
    return check_parsed(parse_artwork(extraction), products)
