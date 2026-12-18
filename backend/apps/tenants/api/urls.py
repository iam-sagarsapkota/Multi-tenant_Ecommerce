from django.urls import path

from . import staff_views, views

auth_urlpatterns = [
    path("signup/", views.SignupView.as_view()),
    path("slug-availability/", views.SlugAvailabilityView.as_view()),
    path("me/stores/", views.MyStoresView.as_view()),
    path("invitations/preview/", staff_views.InvitePreviewView.as_view()),
    path("invitations/accept/", staff_views.InviteAcceptView.as_view()),
]

merchant_urlpatterns = [
    path("tenant/", views.CurrentTenantView.as_view()),
    path("onboarding/", views.OnboardingView.as_view()),
    path("onboarding/store-details/", views.StoreDetailsView.as_view()),
    path("onboarding/publish/", views.PublishView.as_view()),
    path("staff/permissions/", staff_views.PermissionListView.as_view()),
    path("staff/roles/", staff_views.RoleListView.as_view()),
    path("staff/roles/<uuid:pk>/", staff_views.RoleDetailView.as_view()),
    path("staff/members/", staff_views.MemberListView.as_view()),
    path("staff/members/<uuid:pk>/", staff_views.MemberDetailView.as_view()),
    path("staff/invitations/", staff_views.InviteView.as_view()),
]

store_urlpatterns = [
    path("info/", views.StoreInfoView.as_view()),
]
