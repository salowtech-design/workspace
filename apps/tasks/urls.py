from django.urls import path

from apps.tasks import project_views, views

app_name = "tasks"

urlpatterns = [
    path("", views.home, name="home"),
    path("list/<uuid:list_id>/", views.list_view, name="list"),
    path("assigned/", views.assigned_view, name="assigned"),
    path("due/", views.due_soon_view, name="due_soon"),
    path("new-list/", views.new_list, name="new_list"),
    path("list/<uuid:list_id>/add/", views.add_task, name="add"),
    path("list/<uuid:list_id>/rename/", views.rename_list, name="rename_list"),
    path("list/<uuid:list_id>/delete/", views.delete_list, name="delete_list"),
    path("task/<uuid:task_id>/done/", views.toggle, name="toggle"),
    path("task/<uuid:task_id>/edit/", views.edit, name="edit"),
    path("task/<uuid:task_id>/assign/", views.assign_task, name="assign"),
    path("task/<uuid:task_id>/move/", views.move_task, name="move"),
    path("list/<uuid:list_id>/clear-completed/", views.clear_completed, name="clear_completed"),
    path("task/<uuid:task_id>/reorder/", views.reorder_task, name="reorder"),
    path("task/<uuid:task_id>/delete/", views.delete_task, name="delete"),
    path("trash/", views.trash_view, name="trash"),
    path("trash/task/<uuid:task_id>/restore/", views.restore_task, name="restore_task"),
    path("trash/list/<uuid:list_id>/restore/", views.restore_list, name="restore_list"),
    path("projects/", project_views.projects_home, name="projects"),
    path("projects/new/", project_views.new_project, name="new_project"),
    path("projects/<uuid:project_id>/", project_views.project_view, name="project"),
    path("projects/<uuid:project_id>/rename/", project_views.rename_project, name="project_rename"),
    path("projects/<uuid:project_id>/add/", project_views.add_project_task, name="project_add"),
    path(
        "projects/task/<uuid:task_id>/move/", project_views.move_project_task, name="project_move"
    ),
    path(
        "projects/task/<uuid:task_id>/edit/", project_views.edit_project_task, name="project_edit"
    ),
    path(
        "projects/task/<uuid:task_id>/delete/",
        project_views.delete_project_task,
        name="project_delete",
    ),
    path("projects/<uuid:project_id>/trash/", project_views.project_trash, name="project_trash"),
    path("projects/task/<uuid:task_id>/restore/", project_views.restore_project_task, name="project_restore"),
    path(
        "projects/<uuid:project_id>/milestones/new/",
        project_views.add_milestone,
        name="milestone_add",
    ),
    path("projects/<uuid:project_id>/milestones/<int:milestone_id>/edit/", project_views.edit_milestone, name="milestone_edit"),
    path(
        "projects/task/<uuid:task_id>/milestone/",
        project_views.task_milestone,
        name="project_milestone",
    ),
    path(
        "projects/task/<uuid:task_id>/comments/",
        project_views.task_comments,
        name="project_comments",
    ),
    path(
        "projects/task/<uuid:task_id>/comments/<int:comment_id>/edit/",
        project_views.edit_task_comment,
        name="project_comment_edit",
    ),
    path(
        "projects/task/<uuid:task_id>/comments/<int:comment_id>/delete/",
        project_views.delete_task_comment,
        name="project_comment_delete",
    ),
    path(
        "projects/task/<uuid:task_id>/assign/",
        project_views.assign_project_task,
        name="project_assign",
    ),
    path("projects/<uuid:project_id>/members/add/", project_views.add_member, name="member_add"),
    path("projects/<uuid:project_id>/members/remove/", project_views.remove_member, name="member_remove"),
    path("projects/<uuid:project_id>/members/role/", project_views.member_role, name="member_role"),
    path("projects/<uuid:project_id>/milestones/<int:milestone_id>/delete/", project_views.delete_milestone, name="milestone_delete"),
    path("projects/<uuid:project_id>/columns/new/", project_views.add_column, name="column_add"),
    path("projects/<uuid:project_id>/columns/<int:column_id>/rename/", project_views.rename_column, name="column_rename"),
    path("projects/<uuid:project_id>/columns/<int:column_id>/move/", project_views.move_column, name="column_move"),
    path("projects/<uuid:project_id>/columns/<int:column_id>/delete/", project_views.delete_column, name="column_delete"),
]
