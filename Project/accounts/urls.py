
from django.urls import path

from .views import (
    admin_dashboard,
    create_staff_account,
    delete_account,
    lecturer_dashboard,
    login_view,
    logout_view,
    protected_view_example,
    student_dashboard,
    ta_dashboard,
)

urlpatterns = [
    path("login/", login_view, name="login"),
    path("logout/", logout_view, name="logout"),
    path("dashboard/admin/", admin_dashboard, name="admin_dashboard"),
    path("dashboard/lecturer/", lecturer_dashboard, name="lecturer_dashboard"),
    path("dashboard/ta/", ta_dashboard, name="ta_dashboard"),
    path("dashboard/student/", student_dashboard, name="student_dashboard"),
    path("protected/", protected_view_example, name="protected_view_example"),
    path("staff/create/", create_staff_account, name="create_staff_account"),
    path("staff/delete/<int:user_id>/", delete_account,name="delete_account"),
]
