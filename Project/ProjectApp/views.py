import logging

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, IntegrityError
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy
from django.utils.dateformat import format as format_date
from django.views import View

from . import services
from .forms import AvailabilityFormSet, CourseForm, OfficeHourProposalForm, ReviewDecisionForm, ReviewFilterForm
from .models import Course, OfficeHour, StaffAssignment
from .roles import is_administrator, is_instructor, is_office_hours_staff


logger = logging.getLogger(__name__)
POSITIONS = (("instructor", "Instructor", StaffAssignment.Role.INSTRUCTOR), ("ta1", "TA 1", StaffAssignment.Role.TA), ("ta2", "TA 2", StaffAssignment.Role.TA))


class AdministratorRequiredMixin(LoginRequiredMixin, UserPassesTestMixin):
    login_url = reverse_lazy("login")

    def test_func(self):
        return is_administrator(self.request.user)


class CourseListView(AdministratorRequiredMixin, View):
    def get(self, request):
        query = request.GET.get("q", "").strip()
        courses = Course.objects.all()
        if query:
            courses = courses.filter(Q(course_number__icontains=query) | Q(course_name__icontains=query))
        return render(request, "courses/list.html", {"courses": courses, "query": query})


class CourseDetailView(AdministratorRequiredMixin, View):
    def get(self, request, pk):
        course = get_object_or_404(Course.objects.prefetch_related("staff_assignments__user", "staff_assignments__availability"), pk=pk)
        return render(request, "courses/detail.html", {"course": course})


class CourseCreateView(AdministratorRequiredMixin, View):
    def get(self, request):
        return self.render_form(request)

    def render_form(self, request, form=None, sections=None):
        if form is None:
            form = CourseForm()
        if sections is None:
            sections = [(key, label, AvailabilityFormSet(prefix=key, error_messages={"too_few_forms": f"Provide at least one available time range for {label}."})) for key, label, _ in POSITIONS]
        return render(request, "courses/create.html", {"form": form, "sections": sections})

    def post(self, request):
        if request.POST.get("action") == "cancel":
            return redirect("courses:list")
        data = request.POST.copy()
        add_range = data.get("add_range")
        if add_range in {position[0] for position in POSITIONS}:
            try:
                count = int(data.get(f"{add_range}-TOTAL_FORMS", 0))
            except (ValueError, TypeError):
                count = 0
            data[f"{add_range}-TOTAL_FORMS"] = str(min(max(count, 0) + 1, 50))
        form = CourseForm(data)
        sections = [(key, label, AvailabilityFormSet(data, prefix=key, error_messages={"too_few_forms": f"Provide at least one available time range for {label}."})) for key, label, _ in POSITIONS]
        if add_range:
            return self.render_form(request, form, sections)
        valid = form.is_valid()
        for _, _, formset in sections:
            valid = formset.is_valid() and valid
        if valid:
            staff = []
            for (key, _, role), (_, _, formset) in zip(POSITIONS, sections):
                ranges = [{field: row.cleaned_data[field] for field in ("location", "date", "start_time", "end_time")} for row in formset if row.cleaned_data and not row.cleaned_data.get("DELETE")]
                staff.append((form.cleaned_data[key], role, ranges))
            try:
                course = services.create_course(course_number=form.cleaned_data["course_number"], course_name=form.cleaned_data["course_name"], staff=staff)
            except ValidationError as error:
                form.add_error(None, " ".join(error.messages))
            except IntegrityError:
                if Course.objects.filter(course_number=form.cleaned_data["course_number"]).exists():
                    form.add_error("course_number", "A course with this course number already exists.")
                else:
                    logger.exception("Course creation failed")
                    form.add_error(None, "The course could not be created. Please try again.")
            except DatabaseError:
                logger.exception("Course creation failed")
                form.add_error(None, "The course could not be created. Please try again.")
            else:
                messages.success(request, f"Course {course.course_number} was created successfully.")
                return redirect("courses:detail", pk=course.pk)
        return self.render_form(request, form, sections)


class CourseDeleteView(AdministratorRequiredMixin, View):
    def missing_course(self, request):
        messages.error(request, "The course no longer exists.")
        return redirect("courses:list")

    def get(self, request, pk):
        course = Course.objects.filter(pk=pk).first()
        if course is None:
            return self.missing_course(request)
        return render(request, "courses/delete.html", {"course": course})

    def post(self, request, pk):
        course = Course.objects.filter(pk=pk).first()
        if course is None:
            return self.missing_course(request)
        if request.POST.get("action") == "cancel":
            return redirect("courses:detail", pk=pk)
        if request.POST.get("confirm") != "yes":
            return render(request, "courses/delete.html", {"course": course, "error": "Please confirm deletion before continuing."})
        try:
            services.delete_course(pk)
        except Course.DoesNotExist:
            return self.missing_course(request)
        except DatabaseError:
            logger.exception("Course deletion failed")
            return render(request, "courses/delete.html", {"course": course, "error": "The course could not be deleted. Please try again."})
        messages.success(request, f"Course {course.course_number} was deleted successfully.")
        return redirect("courses:list")


# ---------------------------------------------------------------------------
# PB-10: Propose office hours for my courses (P11 My office hours, P12 Propose)
# ---------------------------------------------------------------------------

class OfficeHoursStaffRequiredMixin(LoginRequiredMixin, UserPassesTestMixin):
    """Anonymous users go to the login page; other roles get the 403 page."""

    login_url = reverse_lazy("login")
    permission_denied_message = "Only instructors and TAs can propose office hours."

    def test_func(self):
        return is_office_hours_staff(self.request.user)

    def handle_no_permission(self):
        if not self.request.user.is_authenticated:
            return super().handle_no_permission()
        return render(self.request, "403.html", {"permission_message": self.get_permission_denied_message()}, status=403)


class MyOfficeHoursView(OfficeHoursStaffRequiredMixin, View):
    def get(self, request):
        hours = (
            OfficeHour.objects.filter(assignment__user=request.user)
            .select_related("assignment__course")
            .order_by("date", "start_time")
        )
        return render(request, "office_hours/my_office_hours.html", {
            "hours": hours,
            "can_propose": services.assigned_courses(request.user).exists(),
            "timezone_label": services.OFFICE_HOURS_TZ_LABEL,
        })


class OfficeHourProposalView(OfficeHoursStaffRequiredMixin, View):
    def get(self, request):
        return self.render_form(request, OfficeHourProposalForm(user=request.user))

    def post(self, request):
        form = OfficeHourProposalForm(request.POST, user=request.user)
        if form.is_valid():
            data = form.cleaned_data
            try:
                services.create_proposal(
                    staff=request.user, course=data["course"], day=data["date"],
                    start_time=data["start_time"], end_time=data["end_time"], url=data["meeting_url"],
                )
            except ValidationError as error:
                form.add_service_errors(error)
            except DatabaseError:
                logger.exception("Office hour proposal failed")
                form.add_error(None, "The office hours could not be submitted. Please try again.")
            else:
                messages.success(request, "Office hours submitted for approval.")
                return redirect("my_office_hours")
        return self.render_form(request, form)

    def render_form(self, request, form):
        return render(request, "office_hours/propose.html", {
            "form": form, "timezone_label": services.OFFICE_HOURS_TZ_LABEL,
        })


# ---------------------------------------------------------------------------
# PB-14: Approve proposed office hours (P13 Review office hours)
# ---------------------------------------------------------------------------

class InstructorRequiredMixin(OfficeHoursStaffRequiredMixin):
    permission_denied_message = "Only instructors can review office hours."

    def test_func(self):
        return is_instructor(self.request.user)


class OfficeHourReviewView(InstructorRequiredMixin, View):
    def get(self, request):
        return self.render_page(request, ReviewFilterForm(request.GET or None, instructor=request.user))

    def post(self, request):
        filter_form = ReviewFilterForm(request.GET or None, instructor=request.user)
        form = ReviewDecisionForm(request.POST)
        if not form.is_valid():
            return self.render_page(request, filter_form, errors=["Choose a proposal to review."])
        data = form.cleaned_data
        try:
            hour = services.review_proposal(
                instructor=request.user, proposal_id=data["proposal_id"],
                decision=data["decision"], note=data["review_note"],
            )
        except PermissionDenied as error:
            return render(request, "403.html", {"permission_message": str(error)}, status=403)
        except ValidationError as error:
            return self.render_page(request, filter_form, errors=error.messages, failed=form)
        except DatabaseError:
            logger.exception("Office hour review failed")
            return self.render_page(request, filter_form, errors=["The review could not be saved. Please try again."], failed=form)
        messages.success(request, self.success_message(hour))
        return redirect(request.get_full_path())  # same page and course filter (N16)

    def render_page(self, request, filter_form, errors=None, failed=None):
        return render(request, "office_hours/review.html", {
            "filter_form": filter_form,
            "proposals": services.review_queue(request.user, filter_form.selected_course()),
            "errors": errors or [],
            "failed_id": failed.cleaned_data["proposal_id"] if failed else None,
            "failed_note": failed.cleaned_data["review_note"] if failed else "",
            "timezone_label": services.OFFICE_HOURS_TZ_LABEL,
        })

    @staticmethod
    def success_message(hour):
        when = (
            f"{format_date(hour.date, 'D, M j')}, "
            f"{format_date(hour.start_time, 'g:i A')}–{format_date(hour.end_time, 'g:i A')}"
        )
        course = hour.assignment.course.course_number
        if hour.status == OfficeHour.Status.APPROVED:
            count = hour.slots.count()
            return f"Approved {course} office hours on {when}: {count} time slot{'s' if count != 1 else ''} created."
        return f"Rejected {course} office hours on {when}."
