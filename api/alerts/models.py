import uuid

from django.db import models
from django_mongodb_backend.managers import MongoManager


class AlertSubscription(models.Model):
    """One user's "email me when SYMBOL moves more than threshold_pct%" — the
    "cause" of the move is filled in from services.forecasting.rationale at
    send time, not stored here."""

    email           = models.CharField(max_length=254, db_index=True)
    symbol          = models.CharField(max_length=32)
    threshold_pct   = models.FloatField(default=3.0)   # abs % move that triggers
    token           = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    is_active       = models.BooleanField(default=False)   # confirm-gated, like newsletter.Subscriber
    created_at      = models.DateTimeField(auto_now_add=True)
    confirmed_at    = models.DateTimeField(null=True, blank=True)
    unsubscribed_at = models.DateTimeField(null=True, blank=True)
    last_alerted_at = models.DateTimeField(null=True, blank=True)   # cooldown gate

    objects = MongoManager()

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['symbol', 'is_active'])]
        unique_together = [('email', 'symbol')]

    def __str__(self):
        return f'{self.email} — {self.symbol} ±{self.threshold_pct}%'
