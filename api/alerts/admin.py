from django.contrib import admin

from alerts.models import AlertSubscription


@admin.register(AlertSubscription)
class AlertSubscriptionAdmin(admin.ModelAdmin):
    list_display = ['email', 'symbol', 'threshold_pct', 'is_active', 'created_at', 'last_alerted_at']
    list_filter = ['is_active', 'symbol']
    search_fields = ['email', 'symbol']
    readonly_fields = ['token', 'created_at', 'confirmed_at', 'unsubscribed_at', 'last_alerted_at']
