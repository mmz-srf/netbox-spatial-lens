import django_filters
from dcim.choices import DeviceFaceChoices
from dcim.models import DeviceType, ModuleType
from django.db.models import Q
from netbox.filtersets import NetBoxModelFilterSet

from netbox_spatial_lens.faceplate.models import FaceLayout

__all__ = ('FaceLayoutFilterSet',)


class FaceLayoutFilterSet(NetBoxModelFilterSet):
    device_type_id = django_filters.ModelMultipleChoiceFilter(
        queryset=DeviceType.objects.all(),
        label='Device type (ID)',
    )
    module_type_id = django_filters.ModelMultipleChoiceFilter(
        queryset=ModuleType.objects.all(),
        label='Module type (ID)',
    )
    face = django_filters.MultipleChoiceFilter(choices=DeviceFaceChoices)

    class Meta:
        model = FaceLayout
        fields = ('id', 'face')

    def search(self, queryset, name: str, value: str):
        if not value.strip():
            return queryset
        return queryset.filter(
            Q(device_type__model__icontains=value)
            | Q(device_type__manufacturer__name__icontains=value)
            | Q(module_type__model__icontains=value)
            | Q(module_type__manufacturer__name__icontains=value)
        )
