from django.urls import path
from api.views.events import (
    EventListView, EventDetailView, SourceListView,
    PriceLatestView, PriceHistoryView, PriceBarsView,
    NotamZoneListView, NotamHistoryView,
    EarthquakeListView, StaticPointListView,
    TopicListView, TopicDetailView, TopicEventsView,
    SymbolListView,
    SSEStreamView,
)
from api.views.newsletter import (
    SubscribeView, ConfirmView, UnsubscribeView,
    NewsletterListView, NewsletterLatestView, NewsletterDetailView,
)
from api.views.forecasts import ForecastLatestView, ForecastAccuracyView
from api.views.articles import HistoricalArticleListView
from api.views.alerts import AlertSubscribeView, AlertConfirmView, AlertUnsubscribeView

urlpatterns = [
    # ── Events & sources ──────────────────────────────────────────────────────
    path('events/', EventListView.as_view(), name='event-list'),
    path('events/<str:event_id>/', EventDetailView.as_view(), name='event-detail'),
    path('sources/', SourceListView.as_view(), name='source-list'),

    # ── Price streams ─────────────────────────────────────────────────────────
    path('prices/latest/', PriceLatestView.as_view(), name='price-latest'),
    path('prices/<str:symbol>/bars/', PriceBarsView.as_view(), name='price-bars'),
    path('prices/<str:symbol>/', PriceHistoryView.as_view(), name='price-history'),

    # ── NOTAMs ────────────────────────────────────────────────────────────────
    path('notams/', NotamZoneListView.as_view(), name='notam-zones'),
    path('notams/history/', NotamHistoryView.as_view(), name='notam-history'),

    # ── Earthquakes ───────────────────────────────────────────────────────────
    path('earthquakes/', EarthquakeListView.as_view(), name='earthquake-list'),

    # ── Static reference points ───────────────────────────────────────────────
    path('static-points/', StaticPointListView.as_view(), name='static-point-list'),

    # ── Market symbols (curated MarketSymbol panel) ───────────────────────────
    path('symbols/', SymbolListView.as_view(), name='symbol-list'),

    # ── Current global topics ─────────────────────────────────────────────────
    path('topics/', TopicListView.as_view(), name='topic-list'),
    path('topics/<str:slug>/', TopicDetailView.as_view(), name='topic-detail'),
    path('topics/<str:slug>/events/', TopicEventsView.as_view(), name='topic-events'),

    # ── Forecasts (event-fused symbol prediction) ─────────────────────────────
    path('forecasts/latest/', ForecastLatestView.as_view(), name='forecast-latest'),
    path('forecasts/accuracy/', ForecastAccuracyView.as_view(), name='forecast-accuracy'),

    # ── Server-Sent Events ────────────────────────────────────────────────────
    path('sse/', SSEStreamView.as_view(), name='sse-stream'),

    # ── Internal (staff-only) — read already-ingested articles ────────────────
    path('internal/articles/historical/', HistoricalArticleListView.as_view(), name='internal-articles-historical'),

    # ── Newsletter ────────────────────────────────────────────────────────────
    path('newsletter/', NewsletterListView.as_view(), name='newsletter-list'),
    path('newsletter/latest/', NewsletterLatestView.as_view(), name='newsletter-latest'),
    path('newsletter/subscribe/', SubscribeView.as_view(), name='newsletter-subscribe'),
    path('newsletter/confirm/<uuid:token>/', ConfirmView.as_view(), name='newsletter-confirm'),
    path('newsletter/unsubscribe/<uuid:token>/', UnsubscribeView.as_view(), name='newsletter-unsubscribe'),
    path('newsletter/<str:date>/', NewsletterDetailView.as_view(), name='newsletter-detail'),

    # ── Move alerts ───────────────────────────────────────────────────────────
    path('alerts/subscribe/', AlertSubscribeView.as_view(), name='alerts-subscribe'),
    path('alerts/confirm/<uuid:token>/', AlertConfirmView.as_view(), name='alerts-confirm'),
    path('alerts/unsubscribe/<uuid:token>/', AlertUnsubscribeView.as_view(), name='alerts-unsubscribe'),
]
