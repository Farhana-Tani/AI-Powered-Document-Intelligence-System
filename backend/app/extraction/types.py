from dataclasses import dataclass, field
from typing import Any

FIELDS = ["invoice_number", "invoice_date", "supplier_name", "customer_name",
          "subtotal", "tax", "total", "currency"]


@dataclass
class Extraction:
    """values[f] is None when unknown. meta[f] = {confidence, source, evidence}."""
    values: dict[str, Any] = field(default_factory=lambda: {f: None for f in FIELDS})
    meta: dict[str, dict] = field(default_factory=dict)
    line_items: list[dict] = field(default_factory=list)
    method: str = "rules"
    warnings: list[str] = field(default_factory=list)

    def set(self, name, value, conf, source, evidence=None):
        self.values[name] = value
        self.meta[name] = {"confidence": round(float(conf), 3), "source": source, "evidence": evidence}

    def confidence(self):
        confs = [self.meta[f]["confidence"] for f in FIELDS if self.values.get(f) is not None and f in self.meta]
        return round(sum(confs) / len(confs), 3) if confs else 0.0
