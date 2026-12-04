"""
One face of one device type, as the list of port rectangles drawn over its image.

One row per face rather than one per port: a rack reads the layouts of all its device types in
one query, the editor saves a face in one request, and a face of forty-eight ports is one change
in the change log rather than forty-eight.
"""

from collections.abc import Iterable

from dcim.choices import DeviceFaceChoices
from django.db import models
from django.urls import reverse
from netbox.models import NetBoxModel

from netbox_spatial_lens.faceplate.geometry import KIND_NAMES, PortRect, rects_of, validate_ports

__all__ = (
    'FaceLayout',
    'layouts_for',
)


class FaceLayout(NetBoxModel):
    """
    Where the ports of a device type sit on its front or its rear.

    A port is named by its kind and the name of its template, which is the name every device of
    the type gives the port, so one layout serves every device of the type.
    """

    device_type = models.ForeignKey(
        to='dcim.DeviceType',
        on_delete=models.CASCADE,
        related_name='lens_face_layouts',
    )
    face = models.CharField(
        max_length=10,
        choices=DeviceFaceChoices,
        help_text='The face of the device type the ports are on.',
    )
    ports = models.JSONField(
        default=list,
        blank=True,
        help_text=(
            'A list of {kind, name, x, y, w, h}, in fractions of the face from its top-left corner. '
            f'A kind is one of {KIND_NAMES}.'
        ),
    )

    class Meta:
        ordering = ('device_type', 'face')
        verbose_name = 'face layout'
        constraints = (
            models.UniqueConstraint(fields=('device_type', 'face'), name='%(app_label)s_facelayout_unique_face'),
        )

    def __str__(self) -> str:
        return f'{self.device_type} · {self.get_face_display()}'

    def get_absolute_url(self) -> str:
        return reverse('dcim:devicetype_lens_faces', args=[self.device_type_id])

    def clean(self) -> None:
        super().clean()
        validate_ports(self.ports)


def layouts_for(device_type_ids: Iterable[int], queryset) -> dict[tuple[int, str], dict[tuple[str, str], PortRect]]:
    """
    The stored faces of these device types, in one query, keyed by (device type id, face).

    `queryset` is the layouts the reader may see, so a reader without the permission gets the
    rack drawn as it was before any port was placed.
    """
    ids = set(device_type_ids)
    if not ids:
        return {}
    rows = queryset.filter(device_type_id__in=ids).values_list('device_type_id', 'face', 'ports')
    return {(device_type_id, face): rects_of(ports or []) for device_type_id, face, ports in rows}
