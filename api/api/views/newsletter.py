"""API views — newsletter subscribe, confirm, unsubscribe, list, detail."""
import logging
import uuid

from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle
from rest_framework.views import APIView
from newsletter.models import DailyNewsletter, Subscriber
from ..serializers import (
    NewsletterDetailSerializer,
    NewsletterListSerializer,
    SubscribeSerializer,
)
from services.email.mailer import send_confirmation_email
from api.views.events import _parse_int

logger = logging.getLogger(__name__)


class SubscribeThrottle(AnonRateThrottle):
    rate = '5/hour'


class SubscribeView(APIView):
    """POST /api/newsletter/subscribe/"""
    authentication_classes = []
    throttle_classes = [SubscribeThrottle]

    def post(self, request) -> Response:
        """Subscribe an email and activate it immediately.

        Single opt-in: a subscriber is active as soon as they submit the form,
        so the next daily send includes them without a confirmation click.
        The confirmation email is still sent as a welcome/receipt — it carries
        the unsubscribe link, and ConfirmView still honours older links that
        are already sitting in inboxes.
        """
        serializer = SubscribeSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        email = serializer.validated_data['email']
        existing = Subscriber.objects.filter(email=email).first()

        if existing:
            if existing.is_active:
                return Response({'detail': 'You are already subscribed.'}, status=status.HTTP_200_OK)
            # Re-subscribing after an unsubscribe: fresh token so the old
            # unsubscribe link can't be replayed against the new subscription.
            existing.token = uuid.uuid4()
            existing.unsubscribed_at = None
            sub = existing
        else:
            sub = Subscriber.objects.create(email=email)

        sub.is_active = True
        sub.confirmed_at = timezone.now()
        sub.save()

        send_confirmation_email(sub)
        return Response({'detail': 'You are subscribed. Your first briefing arrives with the next daily send.'},
                        status=status.HTTP_201_CREATED)


class ConfirmView(APIView):
    """GET /api/newsletter/confirm/<token>/"""

    def get(self, request, token) -> Response:
        """Idempotent. Subscribers are activated at signup now, so this mostly
        serves links already sitting in inboxes — it must confirm a genuinely
        pending row and report success (not 404) for an already-active one.
        Only reactivates a row that was never unsubscribed."""
        try:
            sub = Subscriber.objects.get(token=token)
        except Subscriber.DoesNotExist:
            return Response({'detail': 'Invalid confirmation link.'}, status=status.HTTP_404_NOT_FOUND)

        if sub.unsubscribed_at and not sub.is_active:
            return Response({'detail': 'This subscription was cancelled. Subscribe again to resume.'},
                            status=status.HTTP_410_GONE)

        if not sub.is_active:
            sub.is_active = True
            sub.confirmed_at = timezone.now()
            sub.save()
        return Response({'detail': 'Subscription confirmed. Welcome aboard!'})


class UnsubscribeView(APIView):
    """GET /api/newsletter/unsubscribe/<token>/"""

    def get(self, request, token) -> Response:
        try:
            sub = Subscriber.objects.get(token=token)
        except Subscriber.DoesNotExist:
            return Response({'detail': 'Invalid unsubscribe link.'}, status=status.HTTP_404_NOT_FOUND)
        if not sub.is_active:
            return Response({'detail': 'This email is already unsubscribed.'})

        sub.is_active = False
        sub.unsubscribed_at = timezone.now()
        sub.save()
        return Response({'detail': 'You have been unsubscribed successfully.'})


class NewsletterListView(APIView):
    """GET /api/newsletter/ — list published newsletters

    Every generated newsletter is public (there is no draft state), so this
    lists all of them regardless of the email send lifecycle in `status`.
    """

    def get(self, request) -> Response:
        limit = _parse_int(request.query_params.get('limit'), 100, 500)
        qs = DailyNewsletter.objects.order_by('-date')
        newsletters = qs[:limit]
        serializer = NewsletterListSerializer(newsletters, many=True)
        return Response({'results': serializer.data, 'count': qs.count()})


class NewsletterLatestView(APIView):
    """GET /api/newsletter/latest/ — retrieve the most recent newsletter

    Most recent by date, published or not yet emailed — a briefing generated at
    06:00 is readable on the site immediately, ahead of the 06:30 send.
    """

    def get(self, request) -> Response:
        newsletter = DailyNewsletter.objects.order_by('-date').first()
        if not newsletter:
            return Response({'detail': 'No newsletter available.'}, status=status.HTTP_404_NOT_FOUND)
        return Response(NewsletterDetailSerializer(newsletter).data)


class NewsletterDetailView(APIView):
    """GET /api/newsletter/<date>/ — retrieve a newsletter by date (YYYY-MM-DD)"""

    def get(self, request, date) -> Response:
        try:
            newsletter = DailyNewsletter.objects.get(date=date)
        except (DailyNewsletter.DoesNotExist, ValueError):
            return Response({'detail': 'Newsletter not found.'}, status=status.HTTP_404_NOT_FOUND)
        return Response(NewsletterDetailSerializer(newsletter).data)

