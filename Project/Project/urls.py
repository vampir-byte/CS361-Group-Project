from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("accounts.urls")),
    path("courses/", include("ProjectApp.urls")),
    path("office-hours/", include("ProjectApp.office_hour_urls")),
]
