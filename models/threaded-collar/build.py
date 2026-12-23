"""Threaded collar: cylindrical cap with simplified external thread grooves."""

from build123d import Box, BuildPart, Cylinder, Locations, Mode


def make(
    inner_diameter: float = 10.0,
    collar_height: float = 12.0,
    outer_diameter: float = 16.0,
    thread_pitch: float = 1.5,
    groove_depth: float = 0.5,
    groove_count: int = 6,
):
    with BuildPart() as collar:
        Cylinder(radius=outer_diameter / 2, height=collar_height)
        Cylinder(radius=inner_diameter / 2, height=collar_height, mode=Mode.SUBTRACT)
        step = collar_height / max(groove_count, 1)
        for i in range(groove_count):
            z = -collar_height / 2 + step * (i + 0.5)
            with Locations((outer_diameter / 2 - groove_depth / 2, 0, z)):
                Box(groove_depth, outer_diameter, thread_pitch, mode=Mode.SUBTRACT)
    return collar.part