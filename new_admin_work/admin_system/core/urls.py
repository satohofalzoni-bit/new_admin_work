from django.urls import path
from . import views

urlpatterns = [
    path('', views.index, name='index'),
    path('login/', views.user_login, name='login'),
    path('register/', views.user_register, name='register'),
    path('logout/', views.user_logout, name='logout'),
    path('user-management/', views.user_management, name='user_management'),
    path('delete-user/<int:user_id>/', views.delete_user, name='delete_user'),
    path('edit-user/<int:user_id>/', views.edit_user, name='edit_user'),
    path('client-management/', views.client_management, name='client_management'),
    path('add-client/', views.add_client, name='add_client'),
    path('edit-client/<int:client_id>/', views.edit_client, name='edit_client'),
    path('delete-client/<int:client_id>/', views.delete_client, name='delete_client'),
    path('permission-control/', views.permission_control, name='permission_control'),
    path('image-draw/', views.image_draw, name='image_draw'),
    path('image-draw/generate/', views.image_draw_generate, name='image_draw_generate'),
    path('video-output/', views.video_output, name='video_output'),
    path(
        'video-output/<int:video_output_id>/generate-video/',
        views.generate_video_output,
        name='generate_video_output',
    ),
    path('customer-questions/<int:question_id>/generate-copy/', views.generate_question_copy, name='generate_question_copy'),
    path('task-reminder/', views.staff_task_reminder, name='staff_task_reminder'),
    path('customer-questions/', views.customer_questions_management, name='customer_questions_management'),
    path(
        'customer-questions/return-link-status/',
        views.customer_questions_return_link_status,
        name='customer_questions_return_link_status',
    ),
    path(
        'customer-questions/client/<int:client_id>/',
        views.customer_questions_legacy_redirect,
        name='customer_questions_by_client',
    ),
    path('media-publish/', views.media_publish_hub, name='media_publish_hub'),
    path('media-publish/cost/', views.media_publish_cost, name='media_publish_cost'),
    path('media-publish/list/', views.media_publish_list, name='media_publish_list'),
]