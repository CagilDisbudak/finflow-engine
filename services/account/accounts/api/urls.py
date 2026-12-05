"""Public routes under ``/api/v1/`` (trailing slash optional). / ``/api/v1/`` altındaki genel yollar."""

from rest_framework.routers import SimpleRouter

from accounts.api.views import AccountViewSet


class OptionalSlashRouter(SimpleRouter):
    """``/accounts`` and ``/accounts/`` both resolve (the gateway forwards paths without a slash)."""

    def __init__(self) -> None:
        super().__init__(trailing_slash=True)
        self.trailing_slash = "/?"


router = OptionalSlashRouter()
router.register("accounts", AccountViewSet, basename="account")

urlpatterns = router.urls
