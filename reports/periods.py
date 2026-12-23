from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from django.utils import timezone


def _parse(text):
    try:
        day = date.fromisoformat(text or "")
    except ValueError:
        return None
    return day if day.year >= 2000 else None


@dataclass(frozen=True)
class Period:
    """A range of whole days in the shop's own time zone."""

    first: date
    last: date

    @classmethod
    def from_request(cls, request, default_days):
        today = timezone.localdate()
        last = min(_parse(request.GET.get("to")) or today, today)
        first = _parse(request.GET.get("from")) or last - timedelta(days=default_days - 1)
        first = min(first, today)
        if first > last:
            first, last = last, first
        # Two years is plenty for one report, and keeps a typed date from loading everything.
        return cls(max(first, last - timedelta(days=730)), last)

    @staticmethod
    def _midnight(day):
        return timezone.make_aware(datetime.combine(day, time.min))

    @property
    def start(self):
        return self._midnight(self.first)

    @property
    def end(self):
        """The first moment after the period."""
        return self._midnight(self.last + timedelta(days=1))

    @property
    def days(self):
        return [self.first + timedelta(days=n) for n in range((self.last - self.first).days + 1)]

    @property
    def slug(self):
        return f"{self.first}-to-{self.last}"
