
from django import forms
from django.core.exceptions import ValidationError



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
