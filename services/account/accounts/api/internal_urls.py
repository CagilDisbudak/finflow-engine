"""Internal routes under ``/internal/v1/``. / ``/internal/v1/`` altındaki iç yollar."""

from django.urls import path

from accounts.api import internal_views as views

urlpatterns = [
    path("balances", views.BalancesView.as_view(), name="internal-balances"),
    path("accounts/by-number/<str:account_number>", views.AccountByNumberView.as_view(),
         name="internal-account-by-number"),
    path("accounts/<str:account_id>", views.AccountDetailView.as_view(), name="internal-account"),
    path("reservations/expired", views.ExpiredReservationsView.as_view(), name="internal-expired-reservations"),
    path("outbox/stats", views.OutboxStatsView.as_view(), name="internal-outbox-stats"),
]
