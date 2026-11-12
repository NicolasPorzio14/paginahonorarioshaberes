from django.urls import path

from . import views, views_f931

app_name = "honorarios"
urlpatterns = [
    path("", views.lista_periodos, name="periodos"),
    path("ir/", views.abrir_periodo, name="abrir_periodo"),
    path("presupuesto/", views.presupuesto, name="presupuesto"),
    path("honorario/<int:pk>/elegir/", views.elegir, name="elegir"),
    path("f931/", views_f931.cargar, name="f931"),
    path("f931/pendiente/<int:pk>/", views_f931.resolver, name="f931_resolver"),
    path("f931/empresa/<int:empresa_id>/", views_f931.cargar_en_empresa, name="f931_empresa"),
    path("<str:periodo>/", views.detalle_periodo, name="periodo"),
    path("<str:periodo>/calcular/", views.calcular, name="calcular"),
    path("<str:periodo>/acciones/", views.acciones, name="acciones"),
    path("<str:periodo>/f931/<int:empresa_id>/", views.subir_f931_empresa, name="f931_fila"),
    path("<str:periodo>/estado/<str:nuevo>/", views.estado, name="estado"),
    path("<str:periodo>/dotacion/", views.dotacion, name="dotacion"),
    path("<str:periodo>/exportar/", views.exportar, name="exportar"),
]
