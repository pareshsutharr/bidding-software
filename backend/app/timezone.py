from datetime import datetime, time
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
# Saved when only the closing date is known. Midnight would close the bid a day early.
END_OF_DAY = time(23, 59)


def only_date_known(closes_at: datetime) -> bool:
    return closes_at.astimezone(IST).time() == END_OF_DAY
