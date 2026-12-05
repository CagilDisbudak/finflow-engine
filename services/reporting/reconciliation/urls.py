from django.urls import path

from reconciliation.api import views

urlpatterns = [
    path("reconciliation/reports", views.ReconciliationReportListView.as_view(), name="reconciliation-reports"),
    path("reconciliation/reports/<uuid:report_id>", views.ReconciliationReportDetailView.as_view(),
         name="reconciliation-report-detail"),
    path("reconciliation/run", views.ReconciliationRunView.as_view(), name="reconciliation-run"),
    path("reconciliation/discrepancies", views.DiscrepancyListView.as_view(), name="reconciliation-discrepancies"),
    path("reconciliation/discrepancies/<uuid:discrepancy_id>", views.DiscrepancyDetailView.as_view(),
         name="reconciliation-discrepancy-detail"),
    path("reconciliation/discrepancies/<uuid:discrepancy_id>/review", views.DiscrepancyReviewView.as_view(),
         name="reconciliation-discrepancy-review"),
]
