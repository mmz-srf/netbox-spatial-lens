"""
Where each port sits on the front or rear face of its device.

NetBox records which ports a device type has but not where they are on its faceplate, so the
rack view used to spread a device's cables evenly across its face. A `FaceLayout` stores one face
of one device type as a list of port rectangles, drawn over the device type's own image in the
Port layout tab, and the rack view then lets each cable leave from the port it is plugged into.

Kept in a package of its own: the layout is a separate concern from the floors and placements
the rest of the plugin stores, and the editor, its API and its rules change together.
"""
