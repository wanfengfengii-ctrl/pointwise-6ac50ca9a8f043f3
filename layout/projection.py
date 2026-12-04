from collections import defaultdict
from dataclasses import dataclass

from observations.revisions import ObservationPoint


@dataclass(frozen=True)
class PinProvenance:
    pin: tuple[int, int]
    points: tuple[ObservationPoint, ...]

    def to_record(self, observation_version):
        return {
            'pin': list(self.pin),
            'points': [
                {'observation_version': observation_version, **point.to_record()}
                for point in self.points
            ],
        }


def project_points(points, viewport):
    groups = defaultdict(list)
    for point in points:
        if viewport.contains(point.coordinate):
            groups[viewport.pin_for(point.coordinate)].append(point)
    return tuple(
        PinProvenance(pin, tuple(sorted(groups[pin], key=lambda point: point.point_id)))
        for pin in sorted(groups)
    )
