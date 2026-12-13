from django.contrib import admin

from .models import Complaint, ComplaintAttachment, ComplaintIssueType


admin.site.register(Complaint)
admin.site.register(ComplaintAttachment)


@admin.register(ComplaintIssueType)
class ComplaintIssueTypeAdmin(admin.ModelAdmin):
    list_display = ['name', 'policy_kind', 'complaint_hours', 'stage', 'applies_to', 'sort_order', 'is_active']
    list_filter = ['policy_kind', 'stage', 'applies_to', 'is_active']
    search_fields = ['code', 'name']
