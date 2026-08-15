from api.views.events import (
    EventListView,
    EventDetailView,
    PriceLatestView,
    PriceHistoryView,
    EarthquakeListView,
    StaticPointListView,
    SSEStreamView,
)
from api.views.newsletter import (
    SubscribeView,
    ConfirmView,
    UnsubscribeView,
    NewsletterListView,
    NewsletterDetailView,
)

__all__ = [
    'EventListView', 'EventDetailView',
    'PriceLatestView', 'PriceHistoryView',
    'EarthquakeListView', 'StaticPointListView',
    'SSEStreamView',
    'SubscribeView', 'ConfirmView', 'UnsubscribeView',
    'NewsletterListView', 'NewsletterDetailView',
]
