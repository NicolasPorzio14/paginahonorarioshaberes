from django.urls import path

from . import views

app_name = "clientes"
urlpatterns = [
    path("", views.estudios, name="estudios"),
    path("estudio/<int:pk>/", views.estudio, name="estudio"),
    path("empresas/", views.empresas, name="empresas"),
    path("empresa/<int:pk>/", views.empresa, name="empresa"),
]
