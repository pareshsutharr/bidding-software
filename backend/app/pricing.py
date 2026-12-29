"""Cost, margin and price ranges. Decimals only. Nothing here may reach a person without VIEW_COSTS,
except `price_range`, which uses only published and our own past rates."""

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.models import BidLine, BidLineCost, CostSettings

ZERO = Decimal(0)
COST_PARTS = ("purchase", "freight", "installation", "warranty", "other")
MIN_SAMPLES = 5
YEAR = Decimal(365)


def money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), ROUND_HALF_UP)


@dataclass
class Figures:
    total: Decimal  # what the buyer pays, with GST
    before_gst: Decimal
    goods: Decimal
    overhead: Decimal
    finance: Decimal
    portal: Decimal
    cost: Decimal
    margin: Decimal
    margin_percent: Decimal | None


@dataclass
class Inputs:
    """Everything needed to work out a margin. `missing` says in words what nobody has entered."""

    lines: list[tuple[Decimal, Decimal, Decimal]] = field(default_factory=list)  # quantity, unit cost, GST %
    charges: CostSettings | None = None
    emd: Decimal = ZERO
    epbg_percent: Decimal = ZERO
    missing: list[str] = field(default_factory=list)


SETTING_LABELS = {
    "overhead_percent": "Overhead %",
    "finance_percent": "Finance cost % a year",
    "emd_days": "Days the EMD is held",
    "epbg_days": "Days the ePBG is held",
    "portal_percent": "Portal charge %",
}


def collect(
    lines: list[BidLine],
    costs: dict[int, BidLineCost],
    charges: CostSettings | None,
    emd: Decimal | None,
    epbg_percent: Decimal | None,
) -> Inputs:
    out = Inputs(charges=charges)
    for number, line in enumerate(lines, 1):
        cost = costs.get(line.id)
        parts = [getattr(cost, p) if cost else None for p in COST_PARTS]
        blank = [p for p, v in zip(COST_PARTS, parts, strict=True) if v is None]
        if blank:
            out.missing.append(f"Item {number}: {', '.join(blank)} cost")
        if line.gst_percent is None:
            out.missing.append(f"Item {number}: GST %")
        if line.quantity is None:
            out.missing.append(f"Item {number}: quantity")
        if not blank and line.gst_percent is not None and line.quantity is not None:
            out.lines.append((line.quantity, sum(parts, ZERO), line.gst_percent))
    out.missing += [
        f"Charges: {label}"
        for name, label in SETTING_LABELS.items()
        if charges is None or getattr(charges, name) is None
    ]
    if emd is None:
        out.missing.append("EMD we pay for this bid")
    if epbg_percent is None:
        out.missing.append("ePBG % for this bid")
    out.emd, out.epbg_percent = emd or ZERO, epbg_percent or ZERO
    return out


def portal_charge(total: Decimal, charges: CostSettings) -> Decimal:
    if charges.portal_free_up_to is not None and total <= charges.portal_free_up_to:
        return ZERO
    charge = total * charges.portal_percent / 100
    return min(charge, charges.portal_maximum) if charges.portal_maximum is not None else charge


def figures(inputs: Inputs, rates: list[Decimal | None]) -> Figures | None:
    """Margin at these unit rates (GST included). None if anything needed is not known."""
    if inputs.missing or not rates or len(rates) != len(inputs.lines) or any(r is None for r in rates):
        return None
    c = inputs.charges
    total = before_gst = goods = ZERO
    for (quantity, unit_cost, gst), rate in zip(inputs.lines, rates, strict=True):
        amount = money(quantity * rate)
        total += amount
        before_gst += amount / (1 + gst / 100)
        goods += quantity * unit_cost
    # Each part is rounded before it is added, so the figures on the screen add up exactly.
    before_gst, goods = money(before_gst), money(goods)
    overhead = money(goods * c.overhead_percent / 100)
    # Money tied up in the EMD, and in the ePBG, which is a share of the order value.
    held = inputs.emd * c.emd_days + total * inputs.epbg_percent / 100 * c.epbg_days
    finance = money(held * c.finance_percent / 100 / YEAR)
    portal = money(portal_charge(total, c))
    cost = goods + overhead + finance + portal
    margin = before_gst - cost
    return Figures(
        total=total,
        before_gst=before_gst,
        goods=goods,
        overhead=overhead,
        finance=finance,
        portal=portal,
        cost=cost,
        margin=margin,
        margin_percent=money(margin / before_gst * 100) if before_gst else None,
    )


def auction_steps(
    inputs: Inputs, start: list[Decimal], floor: list[Decimal], step: Decimal, most: int = 200
) -> list[dict[str, Any]]:
    """Totals from our rate down to the lowest approved total, each with its margin. For reading only."""
    quantities = [q for q, _, _ in inputs.lines]
    top = sum((money(q * r) for q, r in zip(quantities, start, strict=True)), ZERO)
    bottom = sum((money(q * r) for q, r in zip(quantities, floor, strict=True)), ZERO)
    if step <= 0 or top < bottom:
        return []
    totals, total = [], top
    while total > bottom and len(totals) < most:
        totals.append(total)
        total -= step
    totals.append(bottom)
    out = []
    for total in totals:
        # Move every rate the same share of the way from our rate to its floor.
        share = (top - total) / (top - bottom) if top != bottom else ZERO
        at = figures(inputs, [s - (s - f) * share for s, f in zip(start, floor, strict=True)])
        out.append(
            {
                "total": total,
                "margin": at.margin if at else None,
                "margin_percent": at.margin_percent if at else None,
                "is_minimum": total == bottom,
            }
        )
    return out


def price_range(rates: list[Decimal]) -> tuple[Decimal, Decimal, Decimal] | None:
    """The middle half of past L1 rates, and the median. None when there are too few to say anything."""
    if len(rates) < MIN_SAMPLES:
        return None
    ordered = sorted(rates)

    def at(share: Decimal) -> Decimal:
        place = share * (len(ordered) - 1)
        low = int(place)
        high = min(low + 1, len(ordered) - 1)
        return money(ordered[low] + (ordered[high] - ordered[low]) * (place - low))

    return at(Decimal("0.25")), at(Decimal("0.5")), at(Decimal("0.75"))
