from django.contrib import admin
from django.urls import include, path
from ProjectApp.views import create_staff_account

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("accounts.urls")),
    path("courses/", include("ProjectApp.urls")),
    path("staff/create/", create_staff_account, name="create_staff_account"),
]


