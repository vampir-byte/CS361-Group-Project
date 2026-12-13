"""PB-10 pages: P11 My office hours and P12 Propose office hours."""
from django.urls import path

from .views import MyOfficeHoursView, OfficeHourProposalView


urlpatterns = [
    path("", MyOfficeHoursView.as_view(), name="my_office_hours"),
    path("propose/", OfficeHourProposalView.as_view(), name="propose_office_hours"),
]
