from datetime import date, datetime, timedelta, timezone
import jdatetime
from .uploads import *  # noqa: F401,F403
from ..config import FESTIVAL_START_DATE, FESTIVAL_END_DATE

TEHRAN_TZ = timezone(timedelta(hours=3, minutes=30))

PERSIAN_MONTHS = (
    "",
    "فروردین",
    "اردیبهشت",
    "خرداد",
    "تیر",
    "مرداد",
    "شهریور",
    "مهر",
    "آبان",
    "آذر",
    "دی",
    "بهمن",
    "اسفند",
)

PERSIAN_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def to_persian_digits(value: object) -> str:
    return str(value).translate(PERSIAN_DIGITS)


def format_jalali_date(iso_value: str) -> str:
    parsed = date.fromisoformat(iso_value[:10])
    j_date = jdatetime.date.fromgregorian(date=parsed)
    month_name = PERSIAN_MONTHS[j_date.month]
    return f"{to_persian_digits(j_date.day)} {month_name} {to_persian_digits(j_date.year)}"


def _date(value: str) -> datetime:
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=TEHRAN_TZ)
    return dt.astimezone(TEHRAN_TZ)


def festival_phase(now=None) -> str:
    now = now or datetime.now(TEHRAN_TZ)
    if now.tzinfo is None:
        now = now.replace(tzinfo=TEHRAN_TZ)
    start = _date(FESTIVAL_START_DATE)
    end = _date(FESTIVAL_END_DATE)
    if now < start:
        return "countdown"
    if now < end:
        return "festival"
    return "winners"


def festival_context() -> dict:
    phase = festival_phase()
    return {
        "festival_phase": phase,
        "festival_start": FESTIVAL_START_DATE,
        "festival_end": FESTIVAL_END_DATE,
        "festival_start_jalali": format_jalali_date(FESTIVAL_START_DATE),
        "festival_end_jalali": format_jalali_date(FESTIVAL_END_DATE),
        "submissions_open": phase == "countdown",
    }
