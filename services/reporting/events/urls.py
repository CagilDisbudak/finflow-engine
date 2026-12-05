from django.urls import path

from events.api import views

urlpatterns = [
    path("events", views.EventListView.as_view(), name="events"),
    path("events/topics", views.EventTopicsView.as_view(), name="event-topics"),
    path("events/<uuid:event_id>", views.EventDetailView.as_view(), name="event-detail"),
]
