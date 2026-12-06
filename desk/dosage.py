"""Reviewed dosage formula. It runs on the host, not in a sandbox.

2 mu, 1500x dilution, 30 L of water per mu → 40 ml of product and 60 L of water.
"""

from __future__ import annotations


def calc_dosage(area_mu: float, dilution: float, water_l_per_mu: float) -> dict:
    product_ml = area_mu * water_l_per_mu * 1000.0 / dilution
    water_l = area_mu * water_l_per_mu
    return {
        "name": "calc_dosage",
        "where": "host",
        "area_mu": area_mu,
        "dilution": dilution,
        "product_ml": round(product_ml, 2),
        "water_l": round(water_l, 2),
    }
