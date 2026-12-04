from dateutil import tz
from datetime import datetime

def utc_now_iso():
    return datetime.now(tz.UTC).isoformat()
