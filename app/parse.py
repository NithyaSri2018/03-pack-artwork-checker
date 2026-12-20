"""Step 2 of a check: turn raw OCR lines into labelled fields (still no judgement).

Everything here is deliberately tolerant of OCR noise: labels are matched with loose regexes and fuzzy comparison.
Each parsed value keeps a reference to the OCR line it came from (`line`) so a finding can point at it on the image.
"""
import re
from typing import Dict, List, Optional

from .textutil import fuzzy_contains, norm, ratio, strip_bullet

CANONICAL_HEADINGS = {
    "directions": ["DIRECTIONS", "DIRECTIONS FOR USE", "HOW TO USE"],
    "ingredients": ["INGREDIENTS"],
    "caution": ["CAUTION", "CAUTIONS", "WARNING", "WARNINGS"],
}

QTY_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(ml|l|ltr|g|gm|kg)\b", re.I)
NET_RE = re.compile(r"net\s*(?:qty|quantity|content|contents|wt|weight|volume)\.?\W*(\d+(?:\.\d+)?)\s*(ml|l|ltr|g|gm|kg)\b", re.I)
DATE_RE = r"(\d{1,2}\s*[/\-.]\s*\d{2,4}|[A-Za-z]{3,9}\.?\s*\d{4})"
PIN_RE = re.compile(r"\b\d{6}\b")
EMAIL_RE = re.compile(r"[\w.\-+]+@[\w\-]+\.[\w.\-]+")
PHONE_RE = re.compile(r"(?:\+?\d[\d\s\-]{7,}\d)")
# Lines that start the "legal block" on the back. They close any running section (e.g. the ingredient paragraph).
STOP_RE = re.compile(
    r"^(net\s*(qty|quantity|content|wt|weight|volume)|mrp|m\.?r\.?p|batch|b\.?\s*no|mfg|mfd|manufactur|marketed|customer|"
    r"consumer|use\s*before|expiry|exp\b|best\s*before|lic)",
    re.I,
)


def _unit(u: str) -> str:
    u = u.lower()
    return {"ltr": "l", "gm": "g"}.get(u, u)


def parse_number(s: str) -> Optional[float]:
    try:
        return float(s.replace(",", ""))
    except ValueError:
        return None


def is_heading(text: str) -> bool:
    letters = re.sub(r"[^A-Za-z]", "", text)
    return (
        4 <= len(letters) <= 24
        and text.upper() == text
        and not re.search(r"\d", text)
        and len(text.split()) <= 3
        and "-" not in text
    )


def canonical_heading(text: str) -> Optional[str]:
    """Which section a heading line most probably is (fuzzy, so a misspelt heading is still recognised)."""
    best, best_r = None, 0.0
    t = re.sub(r"[^A-Z ]", "", text.upper()).strip()
    for key, names in CANONICAL_HEADINGS.items():
        for n in names:
            r = ratio(t, n)
            if r > best_r:
                best, best_r = key, r
    return best if best_r >= 0.72 else None


def parse_artwork(extraction: dict) -> dict:
    lines: List[dict] = extraction["lines"]
    front = [l for l in lines if l["panel"] == "front"]
    back = [l for l in lines if l["panel"] == "back"]
    out: Dict = {"lines": lines}

    # ---------- FRONT: product name = the largest non-brand text; variant & claims follow it ----------
    cand = [
        l for l in front
        if not re.search(r"\b(front|back)\b", l["text"], re.I)
        and l.get("cap_h")
        and not (re.sub(r"[^A-Za-z]", "", l["text"]).isupper() and len(l["text"].split()) == 1)  # brand wordmark
    ]
    name_lines: List[dict] = []
    if cand:
        mx = max(l["cap_h"] for l in cand)
        group = [l for l in cand if l["cap_h"] >= 0.85 * mx]
        group.sort(key=lambda l: l["bbox"][1])
        name_lines = [group[0]]
        for l in group[1:]:
            if l["bbox"][1] - name_lines[-1]["bbox"][3] < 1.2 * mx:
                name_lines.append(l)
    out["product_name"] = " ".join(l["text"] for l in name_lines) if name_lines else None
    out["product_name_lines"] = name_lines

    front_qty = None
    body: List[dict] = []
    if name_lines:
        y_after = name_lines[-1]["bbox"][3]
        for l in front:
            if l["bbox"][1] <= y_after or re.search(r"\b(front|back)\b", l["text"], re.I):
                continue
            m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(ml|l|ltr|g|gm|kg)\s*", l["text"], re.I)
            if m:
                front_qty = {"value": float(m.group(1)), "unit": _unit(m.group(2)), "text": l["text"], "line": l}
            else:
                body.append(l)
    out["front_qty"] = front_qty
    out["front_body"] = body  # variant + claims, resolved against the master in the rules

    # ---------- BACK ----------
    back.sort(key=lambda l: l["bbox"][1])
    sections: Dict[str, dict] = {}
    headings: List[dict] = []
    current = None
    legal_started = False
    for l in back:
        t = l["text"]
        if re.search(r"\b(front|back)\b", t, re.I) and re.search(r"\d", t):  # "A11 - BACK" tag
            continue
        inline = re.match(r"^\s*(ingredients?|directions?(?:\s+for\s+use)?|how to use|cautions?|warnings?)\s*[:\-]\s*(.+)$", t, re.I)
        if is_heading(t) and not legal_started:
            key = canonical_heading(t) or ("other_" + norm(t))
            headings.append({"key": key, "text": t, "line": l})
            current = sections.setdefault(key, {"heading": l, "lines": []})
            continue
        if inline and not legal_started:
            key = canonical_heading(inline.group(1)) or "other"
            headings.append({"key": key, "text": inline.group(1), "line": l, "inline": True})
            current = sections.setdefault(key, {"heading": l, "lines": []})
            current["lines"].append({**l, "text": inline.group(2)})
            continue
        if STOP_RE.match(strip_bullet(t)) or legal_started:
            legal_started = True
            current = None
            continue
        if current is not None:
            current["lines"].append(l)
    out["headings"] = headings
    out["sections"] = sections

    def section_text(key):
        s = sections.get(key)
        return " ".join(x["text"] for x in s["lines"]).strip() if s else ""

    out["ingredients_text"] = section_text("ingredients")
    out["ingredient_lines"] = sections.get("ingredients", {}).get("lines", [])
    out["directions_text"] = section_text("directions")
    out["caution_text"] = section_text("caution")

    alltext = [l["text"] for l in back + front]
    joined_back = " ".join(l["text"] for l in back)
    out["has_directions"] = bool(out["directions_text"]) or bool(re.search(r"apply|massage|directions|how to use", joined_back, re.I))
    out["has_caution"] = bool(out["caution_text"]) or bool(re.search(r"caution|warning|avoid contact|keep out of reach", joined_back, re.I))

    # --- net quantity (back label) ---
    out["back_qty"] = None
    for l in back:
        m = NET_RE.search(l["text"])
        if m:
            out["back_qty"] = {"value": float(m.group(1)), "unit": _unit(m.group(2)), "text": l["text"], "line": l}
            break
    out["net_label_line"] = next((l for l in back if re.match(r"\s*net\s*(qty|quantity|content|wt|weight|volume)", l["text"], re.I)), None)

    # --- MRP ---
    out["mrp"] = None
    for l in lines:
        # the label itself, or - for text too small to OCR cleanly ("MPPa 648.20") - a garbled label before an amount
        garbled = bool(re.match(r"\W*[mnh][rpn]{1,2}\w?\W*\w{0,3}\W*\d+[.,]\d{2}\b", l["text"], re.I))
        if re.search(r"\bm\s*r\s*p", l["text"], re.I) or garbled:
            m = re.search(r"m\s*r\s*p[^0-9]{0,8}([0-9][0-9,]*(?:\.[0-9]+)?)", l["text"], re.I)
            out["mrp"] = {"text": l["text"], "value": parse_number(m.group(1)) if m else None, "line": l}
            break

    # --- "Inclusive of all taxes" (must be next to the MRP when we know where the MRP is) ---
    tax_lines = [l for l in lines if fuzzy_contains(l["text"], "inclusive of all taxes", 0.78) or fuzzy_contains(l["text"], "incl of all taxes", 0.85)]
    mrp_line = out["mrp"]["line"] if out["mrp"] else None
    if mrp_line is not None:
        near = [l for l in tax_lines if l["panel"] == mrp_line["panel"] and abs(l["bbox"][1] - mrp_line["bbox"][1]) <= 40]
        out["tax_line"] = near[0] if near else None
    else:
        out["tax_line"] = tax_lines[0] if tax_lines else None

    def find(pattern, group=1, flags=re.I):
        for l in back:
            m = re.search(pattern, l["text"], flags)
            if m:
                return {"value": m.group(group).strip(), "line": l, "text": l["text"]}
        return None

    out["batch"] = find(r"batch\s*(?:no\.?|number|#)?\W*([A-Za-z0-9][A-Za-z0-9\-/]{2,})")
    out["batch_label"] = find(r"(batch\s*(?:no\.?|number|#))", 1)
    out["mfg_date"] = find(r"(?:mfg|mfd|manufactur\w*)\.?\s*date\W*" + DATE_RE)
    out["expiry"] = find(r"(?:use\s*before|expiry(?:\s*date)?|exp\.?(?:\s*date)?|best\s*before)\W*" + DATE_RE)

    # --- manufacturer: name + address (may wrap onto following lines) ---
    out["manufacturer"] = None
    for i, l in enumerate(back):
        if re.search(r"manufactured\s*by|manufacturer|mfd\.?\s*by|mfg\.?\s*by|made\s*by", l["text"], re.I) and not re.search(r"marketed", l["text"], re.I):
            parts = [l]
            for nxt in back[i + 1 :]:
                if STOP_RE.match(strip_bullet(nxt["text"])) and not re.match(r"\s*mfg\.?\s*date", nxt["text"], re.I) and not re.match(r"\s*manufactur", nxt["text"], re.I):
                    break
                if re.search(r"marketed|customer|lic", nxt["text"], re.I):
                    break
                if nxt["bbox"][1] - parts[-1]["bbox"][3] > 14:
                    break
                parts.append(nxt)
            text = " ".join(p["text"] for p in parts)
            out["manufacturer"] = {"text": text, "line": l, "lines": parts}
            break

    out["licence"] = find(r"\bl[il1]{1,2}c\w*\.?\s*(?:no\.?)?\W*([A-Za-z0-9][A-Za-z0-9/\-]{4,})")
    out["licence_label"] = find(r"(\bl[il1]{1,2}c\w*)", 1)

    # --- customer care ---
    out["customer_care"] = None
    for l in back + front:
        if re.search(r"customer\s*care|consumer\s*care|helpline|customer\s*support|contact\s*us", l["text"], re.I):
            out["customer_care"] = {
                "text": l["text"],
                "email": bool(EMAIL_RE.search(l["text"])),
                "phone": bool(PHONE_RE.search(re.sub(EMAIL_RE, "", l["text"]))),
                "line": l,
            }
            break
    return out
