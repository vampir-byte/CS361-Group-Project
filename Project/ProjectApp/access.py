"""Shared instructor and student-management access checks.

Any instructor-only page can use these instead of keeping its own copy:
  is_instructor(user)          -> is this an active instructor account?
  taught_courses(instructor)   -> the courses they teach
  InstructorRequiredMixin      -> login + instructor check for class-based views
StudentManagementRequiredMixin -> login + instructor/admin check for account pages
"""

from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.core.exceptions import PermissionDenied
from django.shortcuts import render
from django.urls import reverse_lazy

from accounts.models import User

from .models import Course
from .roles import INSTRUCTOR


def is_instructor(user):
    """True if the user is logged in, active and has the lecturer role."""
    return bool(
        getattr(user, "is_authenticated", False)
        and user.is_active
        and getattr(user, "role", None) == User.Role.LECTURER
    )


def is_admin(user):
    """True if the user is logged in, active and has the admin role."""
    return bool(
        getattr(user, "is_authenticated", False)
        and user.is_active
        and getattr(user, "role", None) == User.Role.ADMIN
    )


def can_manage_students(user):
    """Student account management is available to active lecturers and admins."""
    return is_instructor(user) or is_admin(user)


def taught_courses(instructor):
    """The courses the account teaches as Instructor; no courses for anyone else."""
    if not is_instructor(instructor):
        return Course.objects.none()
    return (
        Course.objects.filter(
            staff_assignments__user=instructor,
            staff_assignments__role=INSTRUCTOR,
        )
        .distinct()
        .order_by("course_type", "course_number")
    )


def manageable_courses(user):
    """All courses for admins, or only taught courses for lecturers."""
    if is_admin(user):
        return Course.objects.all().order_by("course_type", "course_number")
    return taught_courses(user)


class InstructorRequiredMixin(LoginRequiredMixin, UserPassesTestMixin):
    """Lets only active instructors through.

    Anonymous users go to the login page. Everyone else who is refused, and any
    PermissionDenied raised inside the view, gets the 403 page with a message:
    the exception's own text, or else the view's permission_denied_message.
    """

    login_url = reverse_lazy("login")
    permission_denied_message = "Only instructors can access this page."

    def test_func(self):
        return is_instructor(self.request.user)

    def dispatch(self, request, *args, **kwargs):
        try:
            return super().dispatch(request, *args, **kwargs)
        except PermissionDenied as denied:
            message = str(denied) or self.get_permission_denied_message()
            return render(request, "403.html", {"permission_message": message}, status=403)


class StudentManagementRequiredMixin(InstructorRequiredMixin):
    """Lets active lecturers and admins manage student accounts."""

    def test_func(self):
        return can_manage_students(self.request.user)
