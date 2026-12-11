from django.urls import path
from . import views
app_name='accounts'
urlpatterns=[
 path('accounts/',views.user_list,name='user_list'),
 path('accounts/new/',views.user_create,name='user_create'),
 path('accounts/<int:pk>/edit/',views.user_edit,name='user_edit'),
 path('accounts/<int:pk>/lock/',views.user_lock,name='user_lock'),
 path('accounts/<int:pk>/unlock/',views.user_unlock,name='user_unlock'),
 path('roles/',views.role_list,name='role_list'),
 path('roles/<str:role_name>/permissions/',views.role_permissions,name='role_permissions'),
]
