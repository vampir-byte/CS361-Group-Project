"""PB-10 pages P11 My office hours and P12 Propose office hours; PB-14 page P13 Review office hours."""
from django.urls import path

from .views import MyOfficeHoursView, OfficeHourProposalView, OfficeHourReviewView


urlpatterns = [
    path("", MyOfficeHoursView.as_view(), name="my_office_hours"),
    path("propose/", OfficeHourProposalView.as_view(), name="propose_office_hours"),
    path("review/", OfficeHourReviewView.as_view(), name="review_office_hours"),
]
