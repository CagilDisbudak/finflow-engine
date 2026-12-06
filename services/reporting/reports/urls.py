from django.urls import path

from reports.api import views

urlpatterns = [
    path("dashboard/metrics", views.DashboardMetricsView.as_view(), name="dashboard-metrics"),
    path("dashboard/timeseries", views.DashboardTimeseriesView.as_view(), name="dashboard-timeseries"),
    path("dashboard/kafka-lag", views.KafkaLagView.as_view(), name="dashboard-kafka-lag"),
    path("reports/transactions", views.TransactionsReportView.as_view(), name="report-transactions"),
    path("reports/statements", views.StatementView.as_view(), name="report-statements"),
    path("reports/accounts/<uuid:account_id>/state", views.AccountStateView.as_view(), name="report-account-state"),
    path("reports/accounts/<uuid:account_id>/events", views.AccountEventsView.as_view(), name="report-account-events"),
    path("reports/daily-summary", views.DailySummaryReportView.as_view(), name="report-daily-summary"),
    path("reports/failed-payments", views.FailedPaymentsReportView.as_view(), name="report-failed-payments"),
    path("reports/fraud-alerts", views.FraudAlertsReportView.as_view(), name="report-fraud-alerts"),
]
