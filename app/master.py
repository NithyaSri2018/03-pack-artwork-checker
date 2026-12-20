"""Loads the product master (the ground truth each artwork is checked against)."""
import csv
from dataclasses import dataclass
from typing import List

from .config import MASTER_CSV


@dataclass
class Product:
    code: str
    name: str
    variant: str
    net_quantity: str
    mrp: float
    ingredients: List[str]
    claims: List[str]


def load_master(path=MASTER_CSV) -> List[Product]:
    products = []
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            products.append(
                Product(
                    code=row["product_code"].strip(),
                    name=row["product_name"].strip(),
                    variant=row["variant"].strip(),
                    net_quantity=row["net_quantity"].strip(),
                    mrp=float(row["mrp_inr"]),
                    ingredients=[s.strip() for s in row["ingredients_in_order"].split(";") if s.strip()],
                    claims=[s.strip() for s in row["approved_claims"].split(";") if s.strip()],
                )
            )
    return products
