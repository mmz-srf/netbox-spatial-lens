"""
Removing a background image from storage when nothing refers to it any more, and keeping each
storey level in the building it was given in.

Django leaves a stored file behind when its row goes, so without this every deleted layer, every
deleted floor and every replaced image grows the media directory for good.

Signals rather than an override of `FloorLayer.delete()`: a floor deleted with its layers
removes them by cascade, which never calls `delete()` on each one, while `post_delete` is sent
for every row a cascade removes. The file goes after the transaction commits, so a delete that
rolls back keeps its image.
"""

from dcim.models import Location
from django.db import transaction
from django.db.models import Q
from django.db.models.signals import post_delete, pre_save
from django.dispatch import receiver
from utilities.exceptions import AbortRequest

from netbox_spatial_lens.models import FloorLayer, StoreyLevel


def _delete_when_unused(storage, name: str) -> None:
    """
    Delete one stored file after the commit, unless another layer still points at it.
    """

    def delete() -> None:
        if not FloorLayer.objects.filter(file=name).exists():
            storage.delete(name)

    transaction.on_commit(delete)


@receiver(post_delete, sender=FloorLayer)
def delete_layer_file(sender, instance: FloorLayer, **kwargs) -> None:
    if instance.file:
        _delete_when_unused(instance.file.storage, instance.file.name)


@receiver(pre_save, sender=FloorLayer)
def delete_replaced_layer_file(sender, instance: FloorLayer, **kwargs) -> None:
    if not instance.pk:
        return
    previous = FloorLayer.objects.filter(pk=instance.pk).values_list('file', flat=True).first()
    if previous and previous != instance.file.name:
        _delete_when_unused(instance.file.storage, previous)


@receiver(pre_save, sender=Location)
def keep_storey_levels_in_their_building(sender, instance: Location, raw: bool = False, **kwargs) -> None:
    """
    Refuse to move a location that would carry a storey level out of the building it was given in.

    A level is kept once in a building, so a storey moved to another building could land on a
    level taken there. Refusing the move keeps the rule without re-checking it in NetBox's own
    forms; whoever moves the location deletes its levels first, and gives them again after.
    """
    if raw or instance.pk is None:
        return
    moved = Q(location=instance) & (~Q(building_id=instance.parent_id) | ~Q(site_id=instance.site_id))
    if instance.parent_id is None:
        moved |= Q(building=instance) & ~Q(site_id=instance.site_id)
    else:
        # A building put under another location: its storeys would be rooms.
        moved |= Q(building=instance)
    if StoreyLevel.objects.filter(moved).exists():
        raise AbortRequest(
            f'{instance} has a storey level in Spatial Lens, or storeys that have one. A level holds '
            f'within one building: delete the storey levels before moving it, and set them again after.'
        )
