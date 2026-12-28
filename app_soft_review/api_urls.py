from django.urls import path
from . import api

app_name = "soft_review_api"
urlpatterns = [
    path("", api.info, name="info"),
    path("contracts/", api.contracts, name="contracts"),
    path("imports/<str:request_id>/", api.import_result, name="import_result"),
]
