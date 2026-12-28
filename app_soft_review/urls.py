from django.urls import path
from . import api, views

app_name = "soft_review"
urlpatterns = [
    path("", views.contract_list, name="contracts"),
    path("imports/", views.imports, name="imports"),
    path("imports/api/token/", api.create_token, name="api_token_create"),
    path("contracts/add-to-batch/", views.manual_add_many, name="manual_add_many"),
    path("contracts/<int:pk>/", views.contract_detail, name="contract_detail"),
    path("batches/", views.batches, name="batches"),
    path("batches/new/", views.batch_create, name="batch_create"),
    path("batches/<int:pk>/", views.batch_detail, name="batch_detail"),
    path("reviews/<int:pk>/start/", views.review_start, name="review_start"),
    path("reviews/<int:pk>/pause/", views.review_pause, name="review_pause"),
    path("books/", views.books, name="books"),
    path("settings/", views.catalog, name="catalog"),
]
