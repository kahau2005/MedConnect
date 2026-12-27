from django.urls import include, path
from drf_yasg import openapi
from drf_yasg.views import get_schema_view
from rest_framework import permissions

from medconnectapp.admin import admin_site

schema_view = get_schema_view(
    openapi.Info(
        title="MedConnect API",
        default_version="v1",
        description="REST API for the MedConnect online clinic platform.",
        license=openapi.License(name="BSD License"),
    ),
    public=True,
    permission_classes=(permissions.AllowAny,),
)

urlpatterns = [
    path("", include("medconnectapp.urls")),
    path("admin/", admin_site.urls),
    path(
        "swagger<format>/", schema_view.without_ui(cache_timeout=0), name="schema-json"
    ),
    path(
        "swagger/",
        schema_view.with_ui("swagger", cache_timeout=0),
        name="schema-swagger-ui",
    ),
    path("redoc/", schema_view.with_ui("redoc", cache_timeout=0), name="schema-redoc"),
    path(
        "o/",
        include("oauth2_provider.urls", namespace="oauth2_provider"),
    ),
]
