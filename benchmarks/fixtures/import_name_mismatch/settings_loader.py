import yaml
from dateutil.relativedelta import relativedelta
from datetime import date

def load(text: str) -> dict:
    cfg = yaml.safe_load(text)
    cfg["expires"] = date(2026, 1, 1) + relativedelta(months=cfg.get("months", 1))
    return cfg
