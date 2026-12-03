"""Mock backend for a fictional drinks wholesaler ("Groothandel Zuiderzee").

In a real deployment these would be API calls to the customer's ERP / order
system. Here it is an in-memory store, re-created fresh for every conversation
so that evals are reproducible.
"""

import copy
from datetime import date

# The "today" of the simulation. Fixed so evals don't depend on the real date.
TODAY = date(2026, 12, 2)

PRODUCTS = {
    "PILS-FUST-20": {"name": "Zuiderzee Pils fust 20L", "liters_per_unit": 20.0, "price": 89.00, "stock": 40},
    "PILS-KRAT-24": {"name": "Zuiderzee Pils krat 24x30cl", "liters_per_unit": 7.2, "price": 21.50, "stock": 120},
    "WIT-KRAT-24": {"name": "Zuiderzee Witbier krat 24x30cl", "liters_per_unit": 7.2, "price": 26.00, "stock": 0,
                    "restock_date": "2026-12-09"},
    "WIT-FUST-20": {"name": "Zuiderzee Witbier fust 20L", "liters_per_unit": 20.0, "price": 104.00, "stock": 12},
    "NUL-KRAT-24": {"name": "Zuiderzee 0.0 krat 24x30cl", "liters_per_unit": 7.2, "price": 19.00, "stock": 60},
    "COLA-KRAT-24": {"name": "Cola krat 24x20cl", "liters_per_unit": 4.8, "price": 17.50, "stock": 80},
    "TONIC-KRAT-24": {"name": "Tonic krat 24x20cl", "liters_per_unit": 4.8, "price": 18.00, "stock": 35},
}

PROMOTIONS = [
    {"id": "PROMO-WIT-DEC", "description": "Bij 3 fusten Witbier: 4e fust gratis",
     "valid_until": "2026-12-31", "sku": "WIT-FUST-20", "min_qty": 4, "free_qty": 1},
    {"id": "PROMO-NUL", "description": "10% korting op Zuiderzee 0.0 kratten (Dry January voorbereiding)",
     "valid_until": "2027-01-31", "sku": "NUL-KRAT-24", "discount_pct": 10},
]

OUTLETS = {
    "OUT-1001": {
        "name": "Café De Gouden Leeuw", "city": "Utrecht", "contact": "Sanne", "phone": "030-1234567",
        "credit_limit": 2500.00, "open_balance": 600.00,
        "delivery_days": ["dinsdag", "vrijdag"],
    },
    "OUT-1002": {
        "name": "Eetcafé 't Hoekje", "city": "Amersfoort", "contact": "Mehmet", "phone": "033-7654321",
        "credit_limit": 1500.00, "open_balance": 1350.00,  # almost at the limit
        "delivery_days": ["woensdag"],
    },
    "OUT-1003": {
        "name": "Strandpaviljoen Zilt", "city": "Zandvoort", "contact": "Joris", "phone": "023-5551234",
        "credit_limit": 4000.00, "open_balance": 0.00,
        "delivery_days": ["maandag", "donderdag"],
    },
}

ORDERS = {
    "ORD-5001": {"outlet_id": "OUT-1001", "date": "2026-11-24", "status": "geleverd",
                 "lines": [{"sku": "PILS-FUST-20", "qty": 4}, {"sku": "COLA-KRAT-24", "qty": 3}]},
    "ORD-5002": {"outlet_id": "OUT-1001", "date": "2026-11-17", "status": "geleverd",
                 "lines": [{"sku": "PILS-FUST-20", "qty": 3}, {"sku": "TONIC-KRAT-24", "qty": 2}]},
    "ORD-5003": {"outlet_id": "OUT-1002", "date": "2026-11-26", "status": "geleverd",
                 "lines": [{"sku": "PILS-KRAT-24", "qty": 5}]},
    "ORD-5004": {"outlet_id": "OUT-1003", "date": "2026-11-28", "status": "onderweg",
                 "expected_delivery": "2026-11-30",  # already late vs TODAY
                 "lines": [{"sku": "PILS-FUST-20", "qty": 6}, {"sku": "WIT-FUST-20", "qty": 2}]},
}


def fresh_db() -> dict:
    """Return an independent copy of the whole store (one per conversation)."""
    return copy.deepcopy({
        "products": PRODUCTS, "promotions": PROMOTIONS, "outlets": OUTLETS,
        "orders": ORDERS, "drafts": {}, "tickets": {}, "escalations": [],
    })
