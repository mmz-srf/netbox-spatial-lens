from netbox.api.routers import NetBoxRouter

from netbox_spatial_lens.api import views
from netbox_spatial_lens.faceplate.api import FaceLayoutViewSet

app_name = 'netbox_spatial_lens-api'

router = NetBoxRouter()
router.register('floors', views.FloorViewSet)
router.register('floor-layers', views.FloorLayerViewSet)
router.register('rack-placements', views.RackPlacementViewSet)
router.register('face-layouts', FaceLayoutViewSet)

urlpatterns = router.urls
