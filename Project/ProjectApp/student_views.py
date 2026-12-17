"""PB-17: instructors view, edit and reset the passwords of students in their courses."""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import redirect, render
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.cache import never_cache

from . import services
from .access import StudentManagementRequiredMixin
from .forms import EditStudentForm, ResetStudentPasswordForm, StudentFilterForm


class StudentPageMixin(StudentManagementRequiredMixin):
    permission_denied_message = "Only instructors and admins can manage students."


class StudentListView(StudentPageMixin, View):
    """P17 Students."""

    def get(self, request):
        filter_form = StudentFilterForm(request.GET or None, user=request.user)
        students = services.own_course_students(request.user, filter_form.selected_course())
        return render(request, "students/list.html", {"filter_form": filter_form, "students": students})


class EditStudentView(StudentPageMixin, View):
    """P19 Edit student."""

    template_name = "students/edit.html"

    def get(self, request, student_id):
        student = services.get_own_course_student(request.user, student_id)
        form = EditStudentForm(student=student)
        return render(request, self.template_name, {"student": student, "form": form})

    def post(self, request, student_id):
        student = services.get_own_course_student(request.user, student_id)
        form = EditStudentForm(request.POST, student=student)
        if form.is_valid():
            try:
                services.update_student(instructor=request.user, student_id=student_id, **form.cleaned_data)
            except ValidationError as error:
                form.add_service_errors(error)
            else:
                messages.success(request, services.MSG_STUDENT_UPDATED)
                return redirect("students")
        return render(request, self.template_name, {"student": student, "form": form})


@method_decorator(never_cache, name="dispatch")
class ResetStudentPasswordView(StudentPageMixin, View):
    """P20 Reset student password.

    The new password is rendered straight into the response (never redirected), so it
    is never put in the session, a message or a URL, and the page is not cached.
    """

    template_name = "students/reset_password.html"

    def get(self, request, student_id):
        student = services.get_own_course_student(request.user, student_id)
        return self.show(request, student, ResetStudentPasswordForm())

    def post(self, request, student_id):
        student = services.get_own_course_student(request.user, student_id)
        form = ResetStudentPasswordForm(request.POST)
        confirmed = form.is_valid() and form.cleaned_data["confirm"]
        try:
            new_password = services.reset_student_password(
                instructor=request.user, student_id=student_id, confirm=confirmed,
            )
        except ValidationError as error:
            form.add_error("confirm", error)
            return self.show(request, student, form)
        return self.show(request, student, ResetStudentPasswordForm(), new_password)

    def show(self, request, student, form, new_password=None):
        return render(request, self.template_name, {
            "student": student,
            "form": form,
            "new_password": new_password,
            "shown_once_message": services.MSG_PASSWORD_SHOWN_ONCE,
        })
