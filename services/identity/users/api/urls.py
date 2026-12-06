"""URL routes of the users app (mounted under ``/api/v1``). / Kullanıcılar uygulaması rotaları."""

from __future__ import annotations

from django.urls import path

from users.api import views

urlpatterns = [
    path("auth/register", views.RegisterView.as_view(), name="auth-register"),
    path("auth/login", views.LoginView.as_view(), name="auth-login"),
    path("auth/refresh", views.RefreshView.as_view(), name="auth-refresh"),
    path("auth/logout", views.LogoutView.as_view(), name="auth-logout"),
    path("auth/me", views.MeView.as_view(), name="auth-me"),
    path("auth/oidc/config", views.OidcConfigView.as_view(), name="auth-oidc-config"),
    path("auth/oidc/start", views.OidcStartView.as_view(), name="auth-oidc-start"),
    path("auth/oidc/callback", views.OidcCallbackView.as_view(), name="auth-oidc-callback"),
    path("users", views.UserListCreateView.as_view(), name="users"),
    path("users/<uuid:user_id>", views.UserDetailView.as_view(), name="user-detail"),
]
