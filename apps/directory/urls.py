from django.urls import path

from apps.directory.views import (
    directory_list_view,
    add_team_member_view,
    assign_manager_view,
    create_department_view,
    create_team_view,
    manage_org_view,
    edit_profile_view,
    employee_profile_view,
    org_chart_view,
    team_detail_view,
)

app_name = "directory"

urlpatterns = [
    path("", directory_list_view, name="list"),
    path("org/", org_chart_view, name="org"),
    path("profile/<str:employee_id>/", employee_profile_view, name="profile"),
    path("profile/<str:employee_id>/edit/", edit_profile_view, name="edit_profile"),
    path("profile/<str:employee_id>/manager/", assign_manager_view, name="assign_manager"),
    path("manage/", manage_org_view, name="manage"),
    path("manage/departments/new/", create_department_view, name="create_department"),
    path("manage/teams/new/", create_team_view, name="create_team"),
    path("teams/<str:team_code>/members/add/", add_team_member_view, name="add_team_member"),
    path("teams/<str:team_code>/", team_detail_view, name="team_detail"),
]
