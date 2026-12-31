"""An invented reader for tests: picks values from simple "Label: value" lines. Costs nothing."""

import re

from pydantic import BaseModel

from app.llm import Answer

LABELS = {
    "Items": "title",
    "Organisation": "organisation",
    "State": "state",
    "Total quantity": "quantity",
    "EMD amount": "emd_amount",
    "Minimum turnover": "minimum_turnover",
    "Experience years": "experience_years",
    "Bid end": "closes_at",
    "Sample required": "sample_required",
}


class MockProvider:
    model = "mock"

    def read_pdf[T: BaseModel](self, pdf: bytes, system: str, question: str, shape: type[T]) -> Answer[T]:
        from app.doctypes import guess_type
        from app.reading import Pages

        facts, documents, terms, items = [], [], [], []
        for number, text in enumerate(Pages(pdf).text, 1):
            for line in text.splitlines():
                label, _, value = (part.strip() for part in line.partition(":"))
                quote = {"page": number, "quote": line.strip()}
                if label in LABELS:
                    iso = re.sub(r"(\d\d)-(\d\d)-(\d{4}) (\d\d:\d\d)", r"\3-\2-\1T\4", value)
                    facts.append({"key": LABELS[label], "value": iso, **quote})
                elif label == "Documents":
                    documents += [
                        {"name": n.strip(), "doc_type": guess_type(n), "mandatory": True, **quote}
                        for n in value.split(",")
                    ]
                elif label == "ATC":
                    terms.append({"text": value, "page": number})
                elif label == "Line":
                    title, _, quantity = value.rpartition(" x ")
                    items.append(
                        dict(title=title, description="", quantity=quantity, unit="pieces", consignee="")
                        | dict(delivery_days="", page=number, specs=[])
                    )
                elif label == "Spec" and items:
                    name, _, wanted = value.partition("=")
                    items[-1]["specs"].append({"name": name.strip(), "value": wanted.strip()})
        data = shape.model_validate(
            {"facts": facts, "items": items, "required_documents": documents, "added_terms": terms}
        )
        return Answer(data, self.model, 0, 0, None)
