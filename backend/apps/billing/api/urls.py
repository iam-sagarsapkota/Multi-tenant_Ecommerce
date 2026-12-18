from django.urls import path

from . import views

urlpatterns = [
    path("plans/", views.PlanListView.as_view()),
    path("subscription/", views.SubscriptionView.as_view()),
    path("subscription/change-plan/", views.ChangePlanView.as_view()),
    path("subscription/cancel/", views.CancelView.as_view()),
    path("subscription/resume/", views.ResumeView.as_view()),
    path("invoices/", views.InvoiceListView.as_view()),
    path("invoices/<uuid:pk>/", views.InvoiceDetailView.as_view()),
    path("invoices/<uuid:pk>/pdf/", views.InvoicePdfView.as_view()),
]
