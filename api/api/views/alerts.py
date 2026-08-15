"""API views — move-alert subscribe, confirm, unsubscribe."""
import logging
import uuid

from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle
from rest_framework.views import APIView

from alerts.models import AlertSubscription
from alerts.mailer import send_alert_confirmation_email
from ..serializers import AlertSubscribeSerializer

logger = logging.getLogger(__name__)


class AlertSubscribeThrottle(AnonRateThrottle):
    rate = '5/hour'


class AlertSubscribeView(APIView):
    """POST /api/alerts/subscribe/"""
    authentication_classes = []
    throttle_classes = [AlertSubscribeThrottle]

    def post(self, request) -> Response:
        serializer = AlertSubscribeSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        email = serializer.validated_data['email']
        symbol = serializer.validated_data['symbol']
        threshold_pct = serializer.validated_data['threshold_pct']

        existing = AlertSubscription.objects.filter(email=email, symbol=symbol).first()
        if existing:
            existing.threshold_pct = threshold_pct
            if not existing.is_active:
                existing.token = uuid.uuid4()
                existing.confirmed_at = None
                existing.unsubscribed_at = None
            existing.save()
            sub = existing
        else:
            sub = AlertSubscription.objects.create(email=email, symbol=symbol, threshold_pct=threshold_pct)

        if not sub.is_active:
            send_alert_confirmation_email(sub)
            return Response({'detail': 'Please check your email to confirm your alert.'}, status=status.HTTP_201_CREATED)
        return Response({'detail': 'Alert threshold updated.'}, status=status.HTTP_200_OK)


class AlertConfirmView(APIView):
    """GET /api/alerts/confirm/<token>/"""

    def get(self, request, token) -> Response:
        try:
            sub = AlertSubscription.objects.get(token=token, is_active=False)
        except AlertSubscription.DoesNotExist:
            return Response({'detail': 'Invalid or already confirmed link.'}, status=status.HTTP_404_NOT_FOUND)
        sub.is_active = True
        sub.confirmed_at = timezone.now()
        sub.save()
        return Response({'detail': f'Alert confirmed for {sub.symbol}.'})


class AlertUnsubscribeView(APIView):
    """GET /api/alerts/unsubscribe/<token>/"""

    def get(self, request, token) -> Response:
        try:
            sub = AlertSubscription.objects.get(token=token)
        except AlertSubscription.DoesNotExist:
            return Response({'detail': 'Invalid unsubscribe link.'}, status=status.HTTP_404_NOT_FOUND)
        if not sub.is_active:
            return Response({'detail': 'This alert is already unsubscribed.'})

        sub.is_active = False
        sub.unsubscribed_at = timezone.now()
        sub.save()
        return Response({'detail': 'You have been unsubscribed from this alert.'})
