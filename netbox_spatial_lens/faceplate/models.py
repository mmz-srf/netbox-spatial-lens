"""
One face of one device type or module type, as the list of port rectangles drawn over it.

One row per face rather than one per port: a rack reads the layouts of all its device and module
types in one query, the editor saves a face in one request, and a face of forty-eight ports is
one change in the change log rather than forty-eight.
"""

from collections.abc import Iterable

from dcim.choices import DeviceFaceChoices
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.urls import reverse
from netbox.models import NetBoxModel

from netbox_spatial_lens.faceplate.geometry import KIND_NAMES, Layouts, ModuleSlot, rects_of, validate_ports

__all__ = (
    'FaceLayout',
    'layouts_for',
    'modules_for',
)


class FaceLayout(NetBoxModel):
    """
    Where the ports of a device type sit on its front or its rear, or those of a module type on
    the face it shows out of its bay.

    A port is named by its kind and the name of its template, which is the name every device of
    the type gives the port, so one layout serves every device of the type. A module type's
    templates keep their `{module}` token, so its layout serves the module in any bay.
    """

    device_type = models.ForeignKey(
        to='dcim.DeviceType',
        on_delete=models.CASCADE,
        related_name='lens_face_layouts',
        blank=True,
        null=True,
    )
    module_type = models.ForeignKey(
        to='dcim.ModuleType',
        on_delete=models.CASCADE,
        related_name='lens_face_layouts',
        blank=True,
        null=True,
    )
    face = models.CharField(
        max_length=10,
        choices=DeviceFaceChoices,
        help_text='The face the ports are on. A module type has one, its front: the face it shows out of its bay.',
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
        ordering = ('device_type', 'module_type', 'face')
        verbose_name = 'face layout'
        constraints = (
            models.UniqueConstraint(fields=('device_type', 'face'), name='%(app_label)s_facelayout_unique_face'),
            models.UniqueConstraint(fields=('module_type', 'face'), name='%(app_label)s_facelayout_unique_module_face'),
            models.CheckConstraint(
                condition=Q(device_type__isnull=False, module_type__isnull=True)
                | Q(device_type__isnull=True, module_type__isnull=False),
                name='%(app_label)s_facelayout_one_owner',
            ),
        )

    def __str__(self) -> str:
        return f'{self.device_type or self.module_type} · {self.get_face_display()}'

    def get_absolute_url(self) -> str:
        if self.module_type_id:
            return reverse('dcim:moduletype_lens_faces', args=[self.module_type_id])
        return reverse('dcim:devicetype_lens_faces', args=[self.device_type_id])

    def clean(self) -> None:
        super().clean()
        if bool(self.device_type_id) == bool(self.module_type_id):
            raise ValidationError('A face layout belongs to a device type or to a module type, and to one only.')
        if self.module_type_id and self.face != DeviceFaceChoices.FACE_FRONT:
            raise ValidationError({'face': 'A module type has one face, its front: the face it shows out of its bay.'})
        validate_ports(self.ports)


def layouts_for(device_type_ids: Iterable[int], module_type_ids: Iterable[int], queryset) -> Layouts:
    """
    The stored faces of these device types and module types, in one query.

    `queryset` is the layouts the reader may see, so a reader without the permission gets the
    rack drawn as it was before any port was placed.
    """
    device_types, module_types = set(device_type_ids), set(module_type_ids)
    if not device_types and not module_types:
        return Layouts()
    rows = queryset.filter(Q(device_type_id__in=device_types) | Q(module_type_id__in=module_types)).values_list(
        'device_type_id', 'module_type_id', 'face', 'ports'
    )
    layouts = Layouts()
    for device_type_id, module_type_id, face, ports in rows:
        if device_type_id:
            layouts.device_types[(device_type_id, face)] = rects_of(ports or [])
        else:
            layouts.module_types[module_type_id] = rects_of(ports or [])
    return layouts


def modules_for(device_ids: Iterable[int], queryset) -> dict[int, ModuleSlot]:
    """
    The modules installed in these devices, with the bays they sit in, in one query.

    `queryset` is the modules the reader may see: a port on a module they may not see is drawn as
    a port with no place.
    """
    ids = set(device_ids)
    if not ids:
        return {}
    rows = queryset.filter(device_id__in=ids).values_list(
        'pk', 'module_type_id', 'module_bay__name', 'module_bay__position', 'module_bay__module_id'
    )
    return {
        pk: ModuleSlot(module_type_id=type_id, bay_name=bay_name or '', bay_position=position or '', parent_id=parent)
        for pk, type_id, bay_name, position, parent in rows
    }
