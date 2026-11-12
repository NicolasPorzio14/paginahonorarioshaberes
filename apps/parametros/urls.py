from django.urls import path

from . import views

app_name = "parametros"
urlpatterns = [
    path("", views.panel, name="panel"),
    path("ipc/actualizar/", views.actualizar, name="actualizar_ipc"),
    path("aumento/", views.guardar_aumento, name="guardar_aumento"),
]
