from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import Course, User
@admin.register(User)
class LibraryUserAdmin(UserAdmin):
    fieldsets = UserAdmin.fieldsets + (("Library profile", {"fields": ("role", "student_id", "middle_name", "contact_number", "year_level", "course", "approved")}),)
    list_display = ("username", "email", "first_name", "last_name", "role", "approved", "is_active")
    list_filter = ("role", "approved", "is_active")
admin.site.register(Course)
