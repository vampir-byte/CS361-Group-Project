from django import forms
from django.contrib.auth import get_user_model
from django.forms import formset_factory

from . import services
from .models import Course
from .roles import INSTRUCTOR, STAFF_ACCOUNT_ROLES, TA


class StaffChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, user):
        name = user.get_full_name() or user.get_username()
        return f"{name} ({user.email or user.get_username()})"


class CourseForm(forms.ModelForm):
    instructor = StaffChoiceField(queryset=None, label="Instructor")
    ta1 = StaffChoiceField(queryset=None, label="TA 1")
    ta2 = StaffChoiceField(queryset=None, label="TA 2")

    class Meta:
        model = Course
        fields = ["course_number", "course_name"]
        error_messages = {"course_number": {"unique": "A course with this course number already exists."}}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        users = get_user_model().objects.filter(is_active=True)
        for field, role in (("instructor", INSTRUCTOR), ("ta1", TA), ("ta2", TA)):
            self.fields[field].queryset = users.filter(
                role=STAFF_ACCOUNT_ROLES[role]
            ).order_by("first_name", "last_name", "pk")
            self.fields[field].error_messages.update({
                "required": "Exactly one instructor and two TAs are required; select this person.",
                "invalid_choice": f"Select an existing active {role} account for this position.",
            })

    def clean(self):
        data = super().clean()
        staff = [data[key].pk for key in ("instructor", "ta1", "ta2") if key in data]
        if len(staff) != len(set(staff)):
            raise forms.ValidationError("All three staff assignments must be different people.")
        return data


class AvailabilityForm(forms.Form):
    location = forms.CharField(max_length=120)
    date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    start_time = forms.TimeField(widget=forms.TimeInput(attrs={"type": "time"}))
    end_time = forms.TimeField(widget=forms.TimeInput(attrs={"type": "time"}))

    def clean(self):
        data = super().clean()
        if data.get("start_time") and data.get("end_time") and data["end_time"] <= data["start_time"]:
            self.add_error("end_time", "End time must be later than start time.")
        return data


AvailabilityFormSet = formset_factory(
    AvailabilityForm, extra=0, min_num=1, validate_min=True,
    max_num=50, validate_max=True, absolute_max=50, can_delete=True,
)


class CourseChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, course):
        return f"{course.course_number} — {course.course_name}"


class OfficeHourProposalForm(forms.Form):
    """PB-10 P12: one course, one date, a start and end time and a Teams/Zoom link.

    Only the user's assigned courses can be chosen. The time and link rules
    live in services.create_proposal; add_service_errors shows its messages.
    """

    course = CourseChoiceField(queryset=None, empty_label="Select a course")
    date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    start_time = forms.TimeField(widget=forms.TimeInput(attrs={"type": "time", "step": 900}))
    end_time = forms.TimeField(widget=forms.TimeInput(attrs={"type": "time", "step": 900}))
    # Not required here so an empty link gets the same message as a bad one.
    meeting_url = forms.CharField(
        label="Teams or Zoom link", required=False, max_length=500,
        widget=forms.URLInput(attrs={"placeholder": "https://uwm.zoom.us/j/123456789"}),
    )

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["course"].queryset = services.assigned_courses(user)

    def add_service_errors(self, error):
        """Put each message from create_proposal next to the field it is about."""
        field_for = {
            services.MSG_END_BEFORE_START: "end_time",
            services.MSG_IN_PAST: "date",
            services.MSG_NOT_MULTIPLE_OF_15: "end_time",
            services.MSG_BAD_LINK: "meeting_url",
            services.MSG_NOT_ASSIGNED: "course",
        }
        for message in error.messages:
            self.add_error(field_for.get(message), message)


class ReviewFilterForm(forms.Form):
    """PB-14 P13: optional course filter, limited to the instructor's own courses."""

    course = CourseChoiceField(queryset=None, required=False, empty_label="All my courses", label="Course")

    def __init__(self, data=None, *, instructor):
        super().__init__(data)
        self.courses = services.taught_courses(instructor)
        self.fields["course"].queryset = self.courses

    def selected_course(self):
        """The chosen course, or None for all courses (or an invalid choice)."""
        if not self.is_valid():
            return None
        return self.cleaned_data["course"]


class ReviewDecisionForm(forms.Form):
    """PB-14 P13: one Approve or Reject button press. The rules live in services.review_proposal."""

    proposal_id = forms.IntegerField(widget=forms.HiddenInput)
    decision = forms.CharField(required=False)
    review_note = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 2}), label="Note (optional)")
