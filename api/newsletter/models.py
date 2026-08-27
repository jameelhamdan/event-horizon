import uuid

from django.db import models
from django_mongodb_backend.managers import MongoManager


class Subscriber(models.Model):
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('active', 'Active'),
        ('unsubscribed', 'Unsubscribed'),
    ]

    email = models.CharField(max_length=254, unique=True)
    token = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    subscribed_at = models.DateTimeField(auto_now_add=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    # Single opt-in: a subscriber is active the moment they sign up (see
    # api/views/newsletter.py::SubscribeView). Defaulting to True keeps every
    # other creation path — admin, import-export — consistent with the form.
    is_active = models.BooleanField(default=True)
    unsubscribed_at = models.DateTimeField(null=True, blank=True)

    objects = MongoManager()

    class Meta:
        ordering = ['-subscribed_at']

    def __str__(self):
        return self.email


class DailyNewsletter(models.Model):
    # There is no draft state: a newsletter is public the moment it is generated
    # (see services/newsletter/generator.py). `status` tracks the *email* send
    # lifecycle only — it is not a visibility gate, and the public API no longer
    # filters on it.
    STATUS_PUBLISHED = 'published'
    STATUS_SENDING = 'sending'
    STATUS_SENT = 'sent'
    STATUS_ERROR = 'error'
    STATUS_CHOICES = [
        (STATUS_PUBLISHED, 'Published'),
        (STATUS_SENDING, 'Sending'),
        (STATUS_SENT, 'Sent'),
        (STATUS_ERROR, 'Error'),
    ]

    date = models.DateField(unique=True)
    subject = models.CharField(max_length=255)
    body = models.TextField(help_text='Newsletter content in Markdown format')
    articles = models.JSONField(default=list, blank=True, help_text='Snapshot of articles referenced in this newsletter')
    cover_image_url = models.URLField(max_length=512, null=True, blank=True)
    cover_image_credit = models.CharField(max_length=255, null=True, blank=True)
    generated_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    sent_count = models.IntegerField(default=0)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_PUBLISHED)
    event_count = models.IntegerField(default=0)

    objects = MongoManager()

    class Meta:
        ordering = ['-date']

    def __str__(self):
        return f'{self.date} — {self.subject}'
