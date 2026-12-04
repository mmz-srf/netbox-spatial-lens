"""
The face layouts over the REST API. The Port layout editor saves through it, so there is one way
to change a layout and one permission guarding it.
"""

from dcim.api.serializers import DeviceTypeSerializer, ModuleTypeSerializer
from netbox.api.serializers import NetBoxModelSerializer
from netbox.api.viewsets import NetBoxModelViewSet
from rest_framework import serializers

from netbox_spatial_lens.faceplate.filtersets import FaceLayoutFilterSet
from netbox_spatial_lens.faceplate.models import FaceLayout

__all__ = (
    'FaceLayoutSerializer',
    'FaceLayoutViewSet',
)


class FaceLayoutSerializer(NetBoxModelSerializer):
    url = serializers.HyperlinkedIdentityField(view_name='plugins-api:netbox_spatial_lens-api:facelayout-detail')
    device_type = DeviceTypeSerializer(nested=True, required=False, allow_null=True)
    module_type = ModuleTypeSerializer(nested=True, required=False, allow_null=True)

    class Meta:
        model = FaceLayout
        fields = (
            'id',
            'url',
            'display',
            'device_type',
            'module_type',
            'face',
            'ports',
            'tags',
            'custom_fields',
            'created',
            'last_updated',
        )
        brief_fields = ('id', 'url', 'display', 'device_type', 'module_type', 'face')


class FaceLayoutViewSet(NetBoxModelViewSet):
    queryset = FaceLayout.objects.select_related(
        'device_type__manufacturer', 'module_type__manufacturer'
    ).prefetch_related('tags')
    serializer_class = FaceLayoutSerializer
    filterset_class = FaceLayoutFilterSet
