from django.urls import path

from . import views

urlpatterns = [
    path("categories/", views.CategoryListView.as_view()),
    path("categories/reorder/", views.CategoryReorderView.as_view()),
    path("categories/<uuid:pk>/", views.CategoryDetailView.as_view()),
    path("products/", views.ProductListView.as_view()),
    path("products/import/", views.ProductImportView.as_view()),
    path("products/export/", views.ProductExportView.as_view()),
    path("products/jobs/<uuid:pk>/", views.JobDetailView.as_view()),
    path("products/<uuid:pk>/", views.ProductDetailView.as_view()),
    path("products/<uuid:pk>/variants/", views.VariantListView.as_view()),
    path("products/<uuid:pk>/variants/<uuid:variant_id>/", views.VariantDetailView.as_view()),
    path("products/<uuid:pk>/images/upload-url/", views.ImageUploadUrlView.as_view()),
    path("products/<uuid:pk>/images/", views.ImageListView.as_view()),
    path("products/<uuid:pk>/images/reorder/", views.ImageReorderView.as_view()),
    path("products/<uuid:pk>/images/<uuid:image_id>/", views.ImageDetailView.as_view()),
]
