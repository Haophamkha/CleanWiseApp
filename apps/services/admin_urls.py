# apps/services/admin_urls.py
from django.urls import path

from .views import AdminServiceDetailView, AdminServiceListCreateView, AdminServiceOptionImageUploadView
from .views import AdminServiceGroupListCreateView, AdminServiceCodeCheckView

urlpatterns = [
    path('', AdminServiceListCreateView.as_view(), name='admin-service-list-create'),
    path('option-images/', AdminServiceOptionImageUploadView.as_view(), name='admin-service-option-image-upload'),
    path('groups/', AdminServiceGroupListCreateView.as_view(), name='admin-service-groups'),
    path('check-code/', AdminServiceCodeCheckView.as_view(), name='admin-service-check-code'),
    path('<int:pk>/', AdminServiceDetailView.as_view(), name='admin-service-detail'),
]
