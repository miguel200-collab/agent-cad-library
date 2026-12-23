POST_CODE = '''\
from build123d import BuildPart, Cylinder, Locations, Mode


def make(
    diameter: float = 10.0,
    height: float = 20.0,
    groove_width: float = 1.0,
    groove_depth: float = 1.0,
    groove_from_top: float = 5.0,
):
    """Cylinder with an annular (ring) groove around the full circumference."""
    r_out = diameter / 2
    r_in = r_out - groove_depth
    z = height / 2 - groove_from_top - groove_width / 2
    with BuildPart() as post:
        Cylinder(radius=r_out, height=height)
        with Locations((0, 0, z)):
            Cylinder(radius=r_out, height=groove_width, mode=Mode.SUBTRACT)
            Cylinder(radius=r_in, height=groove_width, mode=Mode.ADD)
    return post.part
'''