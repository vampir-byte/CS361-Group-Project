from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.forms import BaseFormSet, formset_factory

from .access import is_admin, manageable_courses, taught_courses
from .models import Course, Section
from .roles import INSTRUCTOR, STAFF_ACCOUNT_ROLES


MAX_SECTIONS_PER_SUBMISSION = 50


class StaffChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, user):
        name = user.get_full_name() or user.get_username()
        return f"{name} ({user.email or user.get_username()})"


def active_staff_accounts(*roles):
    return get_user_model().objects.filter(
        is_active=True, role__in=roles,
    ).order_by("first_name", "last_name", "pk")


class CourseForm(forms.ModelForm):
    lecturer = StaffChoiceField(
        queryset=None,
        error_messages={"invalid_choice": "Select an existing active lecturer."},
    )

    class Meta:
        model = Course
        fields = ["course_type", "course_name", "course_number"]
        help_texts = {"course_type": "For example, COMPSCI."}
        labels = {"course_type": "Subject code"}

    field_order = ["course_type", "course_name", "course_number", "lecturer"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["course_type"].required = True
        self.fields["lecturer"].queryset = active_staff_accounts(STAFF_ACCOUNT_ROLES[INSTRUCTOR])

    def clean_course_type(self):
        return self.cleaned_data["course_type"].upper()


class SectionForm(forms.ModelForm):
    staff = StaffChoiceField(
        queryset=None,
        label="Assigned staff",
        error_messages={"invalid_choice": "Select an existing active lecturer or TA."},
    )

    class Meta:
        model = Section
        fields = ["section_number", "section_type", "start_time", "end_time", "staff"]
        widgets = {
            "start_time": forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
            "end_time": forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["staff"].queryset = active_staff_accounts(*STAFF_ACCOUNT_ROLES.values())


class BaseSectionFormSet(BaseFormSet):
    def clean(self):
        super().clean()
        if any(self.errors):
            return
        numbers = set()
        for form in self.forms:
            if not form.cleaned_data or form.cleaned_data.get("DELETE"):
                continue
            number = form.cleaned_data["section_number"]
            if number in numbers:
                form.add_error("section_number", "Use each section number only once per course.")
            numbers.add(number)


SectionFormSet = formset_factory(
    SectionForm,
    formset=BaseSectionFormSet,
    extra=1,
    max_num=MAX_SECTIONS_PER_SUBMISSION,
    validate_max=True,
    absolute_max=MAX_SECTIONS_PER_SUBMISSION,
    can_delete=True,
)


class BatchStudentForm(forms.Form):
    """Collect the course, sections, and pasted student records for PB-16."""

    course = forms.ModelChoiceField(
        queryset=Course.objects.all(),
        empty_label="Select a course",
        error_messages={"invalid_choice": "Select a course you have access to."},
    )
    sections = forms.ModelMultipleChoiceField(
        queryset=Section.objects.all(),
        help_text="Hold Ctrl (or Cmd) to select more than one section.",
    )
    student_data = forms.CharField(
        widget=forms.Textarea(attrs={"rows": 10}),
        required=False,
        help_text="One student per line: email, first name, last name",
    )

    def clean_sections(self):
        sections = self.cleaned_data.get("sections")
        if not sections:
            raise ValidationError("Select at least one section.")
        return sections

    def clean(self):
        cleaned = super().clean()
        course = cleaned.get("course")
        sections = cleaned.get("sections")
        if course is not None and sections:
            foreign = [section for section in sections if section.course_id != course.pk]
            if foreign:
                self.add_error("sections", "All selected sections must belong to the selected course.")
        return cleaned


class CreateStaffAccountForm(forms.Form):
    """Validate the information needed to create an instructor or TA."""

    first_name = forms.CharField(label="Name", max_length=150, required=True)
    last_name = forms.CharField(label="Last Name", max_length=150, required=True)
    email = forms.EmailField(label="Email Address", required=True)
    password = forms.CharField(
        label="Password",
        widget=forms.PasswordInput,
        strip=False,
    )
    confirm_password = forms.CharField(
        label="Confirm Password",
        widget=forms.PasswordInput,
        strip=False,
    )
    role = forms.CharField(
        max_length=20,
        required=True,
        widget=forms.Select(choices=[
            ("", "Select a role"),
            ("instructor", "Instructor"),
            ("ta", "Teaching Assistant"),
        ]),
    )

    def clean_first_name(self):
        first_name = " ".join(self.cleaned_data.get("first_name", "").split())

        if not first_name:
            raise ValidationError("Name is required.")

        return first_name

    def clean_last_name(self):
        last_name = " ".join(self.cleaned_data.get("last_name", "").split())

        if not last_name:
            raise ValidationError("Last name is required.")

        return last_name

    def clean_password(self):
        password = self.cleaned_data.get("password", "")
        email = self.cleaned_data.get("email", "")
        first_name = self.cleaned_data.get("first_name", "")
        last_name = self.cleaned_data.get("last_name", "")
        user = get_user_model()(
            username=email,
            email=email,
            first_name=first_name,
            last_name=last_name,
        )

        validate_password(password, user=user)
        return password

    def clean(self):
        cleaned_data = super().clean()
        password = cleaned_data.get("password")
        confirm_password = cleaned_data.get("confirm_password")

        if password and confirm_password and password != confirm_password:
            self.add_error("confirm_password", "Passwords do not match.")

        return cleaned_data

    def clean_email(self):
        email = self.cleaned_data.get("email", "").strip().lower()

        if not email:
            raise ValidationError("Email is required.")

        if get_user_model().objects.filter(email__iexact=email).exists():
            raise ValidationError("An account with this email already exists.")

        return email

    def clean_role(self):
        role = self.cleaned_data.get("role", "").strip().lower()

        role_groups = {
            "instructor": "Instructor",
            "ta": "TA",
        }

        if role not in role_groups:
            raise forms.ValidationError("Invalid role. Role must be instructor or TA.")
        group_name = role_groups[role]
        Group.objects.get_or_create(name=group_name)

        return role


# ---------------------------------------------------------------------------
# PB-17: instructor edits students. The rules live in services.py; these forms
# only read and keep the values.
# ---------------------------------------------------------------------------

class CourseChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, course):
        return f"{course.code} {course.course_name}".strip()


class StudentFilterForm(forms.Form):
    course = CourseChoiceField(queryset=Course.objects.none(), required=False, empty_label="All my courses")

    def __init__(self, data=None, *, user):
        super().__init__(data)
        if is_admin(user):
            self.fields["course"].empty_label = "All courses"
        self.fields["course"].queryset = manageable_courses(user)

    def selected_course(self):
        if not self.is_bound:
            return None
        if not self.is_valid():
            return False
        return self.cleaned_data.get("course")


class EditStudentForm(forms.Form):
    first_name = forms.CharField(
        label="First name", required=False, widget=forms.TextInput(attrs={"maxlength": 150}),
    )
    last_name = forms.CharField(
        label="Last name", required=False, widget=forms.TextInput(attrs={"maxlength": 150}),
    )
    email = forms.CharField(
        label="Email", required=False, widget=forms.EmailInput(attrs={"maxlength": 254}),
    )

    def __init__(self, data=None, *, student):
        initial = None
        if data is None:
            initial = {"first_name": student.first_name, "last_name": student.last_name, "email": student.email}
        super().__init__(data, initial=initial)

    def add_service_errors(self, error):
        """Put each message from update_student() next to its field (others on the whole form)."""
        if hasattr(error, "error_dict"):
            for field, field_errors in error.error_dict.items():
                self.add_error(field if field in self.fields else None, field_errors)
        else:
            self.add_error(None, error)


class ResetStudentPasswordForm(forms.Form):
    confirm = forms.BooleanField(
        label="I understand the student's current password will stop working.", required=False,
    )
