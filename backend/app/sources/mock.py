"""Invented bids for development and tests. Nothing here comes from GeM."""

import random
from collections.abc import Iterator
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from app.timezone import IST

# item, category, type, unit price range in rupees, quantity range
PRODUCTS = [
    ("Desktop Computer, 16 GB RAM, 512 GB SSD", "Desktop Computers", "product", (38000, 72000), (5, 400)),
    ("Laptop - Notebook, 14 inch", "Laptop - Notebook", "product", (42000, 95000), (5, 300)),
    ("Multifunction Laser Printer A4", "Multifunction Machines", "product", (14000, 48000), (2, 120)),
    ("Online UPS 10 kVA with batteries", "Online UPS", "product", (85000, 210000), (1, 40)),
    ("LED Street Light 90 W", "LED Luminaire for Road Lighting", "product", (1800, 5200), (50, 5000)),
    (
        "CCTV Surveillance System, supply and installation",
        "CCTV Surveillance",
        "boq",
        (4000, 18000),
        (10, 600),
    ),
    ("Office Chair, revolving, mid back", "Revolving Chairs", "product", (3200, 9800), (10, 800)),
    ("Steel Almirah, 4 shelves", "Steel Shelving Cabinets", "product", (8500, 17000), (5, 300)),
    ("Split Air Conditioner 1.5 Ton, 5 star", "Split Air Conditioners", "product", (34000, 52000), (2, 200)),
    ("RO Water Purifier 50 LPH", "Water Purification Systems", "product", (24000, 78000), (1, 60)),
    ("Hospital Bed, semi fowler", "Hospital Beds", "product", (14000, 39000), (10, 500)),
    ("Nitrile Examination Gloves", "Examination Gloves", "product", (4, 11), (5000, 500000)),
    ("Fire Extinguisher ABC 6 kg", "Portable Fire Extinguishers", "product", (1100, 2900), (20, 1500)),
    ("Network Switch 24 port, managed", "Layer 2 Access Switches", "product", (18000, 96000), (2, 150)),
    (
        "Electrical fittings and cabling work",
        "Custom Bid for Goods - Electrical",
        "boq",
        (600, 9000),
        (50, 2000),
    ),
    (
        "Laboratory equipment as per schedule",
        "Custom Bid for Goods - Laboratory",
        "boq",
        (2500, 60000),
        (5, 200),
    ),
    ("Solar Water Pump 5 HP", "Solar Pumping Systems", "product", (190000, 340000), (1, 80)),
    (
        "Annual maintenance of computers",
        "Annual Maintenance - IT Hardware",
        "service",
        (1200, 4500),
        (20, 900),
    ),
    ("Security manpower service", "Manpower Outsourcing", "service", (180000, 320000), (2, 60)),
    ("Printed stationery and registers", "Printed Stationery", "product", (18, 240), (200, 40000)),
    ("स्कूल बैग (School Bag)", "School Bags", "product", (260, 780), (100, 20000)),
]
BUYERS = [
    ("Ministry of Defence", "Department of Military Affairs", "Indian Army"),
    ("Ministry of Railways", "Indian Railways", "Western Railway"),
    ("Ministry of Health and Family Welfare", "Department of Health", "AIIMS"),
    ("Ministry of Education", "Department of School Education", "Kendriya Vidyalaya Sangathan"),
    ("Ministry of Home Affairs", "Central Armed Police Forces", "Central Reserve Police Force"),
    ("Ministry of Power", "Power Department", "NTPC Limited"),
    ("Ministry of Petroleum and Natural Gas", "Oil Companies", "Indian Oil Corporation Limited"),
    ("Ministry of Communications", "Department of Posts", "India Post"),
    ("State Government", "Education Department", "District Education Office"),
    ("State Government", "Urban Development Department", "Municipal Corporation"),
]
PLACES = [
    ("Gujarat", ("Ahmedabad", "Surat", "Vadodara", "Rajkot")),
    ("Maharashtra", ("Mumbai", "Pune", "Nagpur")),
    ("Delhi", ("New Delhi",)),
    ("Rajasthan", ("Jaipur", "Jodhpur", "Udaipur")),
    ("Uttar Pradesh", ("Lucknow", "Kanpur", "Varanasi")),
    ("Madhya Pradesh", ("Bhopal", "Indore")),
    ("Karnataka", ("Bengaluru", "Mysuru")),
    ("Tamil Nadu", ("Chennai", "Coimbatore")),
    ("West Bengal", ("Kolkata", "Siliguri")),
    ("Assam", ("Guwahati",)),
]


class MockSource:
    key = "mock"
    is_mock = True

    def __init__(self, config: dict[str, Any]):
        self.count = int(config.get("count", 200))
        self.seed = int(config.get("seed", 1))
        # Fixed when the source is created, so that repeating a sync gives identical bids.
        self.anchor = datetime.fromisoformat(config["anchor"]).astimezone(IST)

    def fetch(self) -> Iterator[dict[str, Any]]:
        rng = random.Random(self.seed)
        for number in range(1, self.count + 1):
            yield self._bid(rng, number)

    def _bid(self, rng: random.Random, number: int) -> dict[str, Any]:
        item, category, bid_type, price, quantity = rng.choice(PRODUCTS)
        ministry, department, organisation = rng.choice(BUYERS)
        state, cities = rng.choice(PLACES)
        qty = rng.randint(*quantity)
        value = Decimal(qty * rng.randint(*price)).quantize(Decimal(1000))
        closes = (self.anchor + timedelta(days=rng.uniform(-2, 24))).replace(
            hour=rng.choice((11, 13, 15, 17, 18)), minute=0, second=0, microsecond=0
        )
        # Real bids often leave out the value or EMD, so some are unknown here too.
        return {
            "bid_number": f"GEM/MOCK/B/{number:07d}",
            "title": item,
            "category": category,
            "ministry": ministry,
            "department": department,
            "organisation": organisation,
            "state": state,
            "city": rng.choice(cities),
            "quantity": qty,
            "estimated_value": value if rng.random() < 0.7 else None,
            "emd_amount": (value * 2 / 100).quantize(Decimal(1)) if rng.random() < 0.5 else None,
            "bid_type": bid_type,
            "reverse_auction": rng.choice((True, False, None)),
            "published_at": closes - timedelta(days=rng.randint(10, 21)),
            "closes_at": closes,
        }
