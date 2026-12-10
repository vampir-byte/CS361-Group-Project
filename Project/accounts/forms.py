
from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError


User = get_user_model()


class EmailLoginForm(forms.Form):
    email = forms.EmailField()
    password = forms.CharField(widget=forms.PasswordInput)

    def clean_email(self):
        """Normalize and validate email format and presence."""
        raw_email = self.cleaned_data.get("email", "")
        normalized_email = raw_email.strip().lower()

        if not normalized_email:
            raise ValidationError("Email is required.")
        if "@" not in normalized_email:
            raise ValidationError("Enter a valid email address.")

        self.cleaned_data["email"] = normalized_email
        return normalized_email

    def clean_password(self):
        """Ensure the password is not blank."""
        password = self.cleaned_data.get("password", "")
        if not password:
            raise ValidationError("Password is required.")
        return password

    def clean(self):
        """Coordinate form-wide validation checks."""
        return super().clean()


class CreateStaffAccountForm(forms.Form):
    """Validate the information needed to create an instructor or TA."""

    name = forms.CharField(label="Full Name", max_length=150, required=True)
    email = forms.EmailField(label="Email Address", required=True)
    role = forms.CharField(
        max_length=20,
        required=True,
        widget=forms.Select(choices=[
            ("", "Select a role"),
            ("instructor", "Instructor"),
            ("ta", "Teaching Assistant"),
        ]),
    )

    def clean_name(self):
        name = self.cleaned_data.get("name", "").strip()

        if not name:
            raise ValidationError("Name is required.")

        return name

    def clean_email(self):
        email = self.cleaned_data.get("email", "").strip().lower()

        if not email:
            raise ValidationError("Email is required.")

        if User.objects.filter(email__iexact=email).exists():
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
