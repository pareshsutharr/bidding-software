"""The kinds of document buyers ask for on GeM, used to match a requirement to our library."""

import re
from dataclasses import dataclass

COMPANY, FINANCE, EXPERIENCE, PRODUCT, TENDER = (
    "Company documents",
    "Financial documents",
    "Experience documents",
    "Product documents",
    "Tender documents",
)


@dataclass(frozen=True)
class DocType:
    label: str
    category: str
    section: str  # documents in one section go into one PDF
    pattern: str  # how the name is usually written


# Order matters when guessing from a name: the first pattern that matches wins.
DOC_TYPES: dict[str, DocType] = {
    "atc_letter": DocType(
        "Buyer's added terms (ATC) on our letterhead", TENDER, "ATC acceptance",
        r"\batc\b.*(letter ?head|accept|undertak)|(letter ?head|accept).*\batc\b",
    ),
    "oem_turnover": DocType(
        "OEM turnover certificate", FINANCE, "OEM annual turnover",
        r"\b(oem|manufacturer).*turn ?over|turn ?over.*\boem\b",
    ),
    "oem_authorisation": DocType(
        "OEM authorisation", PRODUCT, "OEM authorisation", r"\boem\b|manufacturer.?s? authori[sz]"
    ),
    "balance_sheet": DocType(
        "Balance sheet", FINANCE, "Bidder turnover", r"balance ?sheet|profit (and|&) loss|\bp ?& ?l\b|audited"
    ),
    "itr": DocType("Income tax return", FINANCE, "Income tax return", r"\bitr\b|income ?tax return"),
    "turnover": DocType("Turnover certificate", FINANCE, "Bidder turnover", r"turn ?over"),
    "past_performance": DocType(
        "Past performance proof", EXPERIENCE, "Past performance", r"past ?perfor?m[ae]n"
    ),
    "experience": DocType(
        "Experience proof", EXPERIENCE, "Experience criteria",
        r"experience|work ?order|purchase ?order|completion cert|similar (work|supply)|\bcrac\b",
    ),
    "mse": DocType(
        "MSE / Udyam registration", COMPANY, "MSE or Startup relaxation",
        r"ud[hy]+[oa]g|udh?yam|\bmsm?e\b|micro.*small|\bnsic\b",
    ),
    "startup": DocType(
        "Startup recognition (DPIIT)", COMPANY, "MSE or Startup relaxation", r"start ?-?up|dpiit"
    ),
    "local_content": DocType(
        "Make in India / local content declaration", COMPANY, "Make in India declaration",
        r"make in india|local (content|supplier)|\bmii\b|\bclass.?(1|i|ii|2)\b",
    ),
    "emd": DocType(
        "EMD proof or bid security declaration", TENDER, "EMD or bid security",
        r"\bemd\b|earnest money|bid secur",
    ),
    "test_report": DocType("Test report", PRODUCT, "Test reports", r"test ?(report|certificate)|\bnabl\b"),
    "bis": DocType("BIS certificate", PRODUCT, "BIS certificate", r"\bbis\b|\bisi\b"),
    "iso": DocType("ISO certificate", COMPANY, "Certificates asked for in ATC", r"\biso\b"),
    "boq_compliance": DocType(
        "Compliance with BOQ specification", PRODUCT, "BOQ specification compliance",
        r"compliance.*(boq|spec)|(boq|spec).*compliance|technical compliance|data ?sheet",
    ),
    "pan": DocType("PAN card", COMPANY, "Company registration papers", r"\bpan\b"),
    "gst_return": DocType("GST return", FINANCE, "GST returns", r"\bgstr\b|\bgst ?r ?\d|gst return"),
    "gst": DocType("GST registration", COMPANY, "Company registration papers", r"\bgst(in)?\b"),
    "incorporation": DocType(
        "Company registration", COMPANY, "Company registration papers",
        r"incorporation|partnership deed|registration of (firm|company)|shop.*establishment",
    ),
    "office_proof": DocType(
        "Office or service centre proof", COMPANY, "Office at buyer's location",
        r"(branch|local|registered|service) ?(office|cent)|office (at|in|proof|address)|rent agreement",
    ),
    "bank": DocType(
        "Bank details or solvency", FINANCE, "Bank documents", r"\bbank\b|solvency|cancel+ed cheque"
    ),
    "undertaking": DocType(
        "Declaration or undertaking", COMPANY, "Declarations",
        r"undertaking|declaration|affidavit|black ?list|debar|integrity pact",
    ),
    "membership": DocType(
        "Other certificate", COMPANY, "Certificates asked for in ATC", r"certificate|membership|licen[cs]e"
    ),
    "other": DocType("Other document", COMPANY, "Other documents", r"$^"),
}  # fmt: skip


def paper_names(text: str) -> list[str]:
    """GeM's "Document required from seller" line as single names. A comma in brackets is part of a name."""
    return [name for n in re.split(r",(?![^()]*\))", text.split("*")[0]) if (name := " ".join(n.split()))]


def guess_type(name: str) -> str:
    """The likely kind, from a file name or the buyer's wording. "other" when nothing fits."""
    text = " ".join(re.sub(r"[_\-.]+", " ", name.casefold()).split())
    return next((key for key, t in DOC_TYPES.items() if re.search(t.pattern, text)), "other")
