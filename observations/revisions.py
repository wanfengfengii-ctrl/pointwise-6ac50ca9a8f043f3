from dataclasses import dataclass

from observations.coordinates import SourceCoordinate, validate_source_coordinate


@dataclass(frozen=True)
class ObservationPoint:
    point_id: str
    coordinate: SourceCoordinate
    source: str

    def to_record(self):
        return {
            'point_id': self.point_id,
            'row': self.coordinate.row,
            'column': self.coordinate.column,
            'source': self.source,
        }


@dataclass(frozen=True)
class ObservationRevision:
    observation_id: str
    revision: int
    points: tuple[ObservationPoint, ...]

    @property
    def version(self):
        return f'{self.observation_id}:{self.revision}'

    def to_record(self):
        return {
            'observation_id': self.observation_id,
            'version': self.version,
            'revision': self.revision,
            'points': [point.to_record() for point in self.points],
        }


def normalize_observation_points(records):
    if not isinstance(records, list):
        raise ValueError('points must be a list')
    points = {}
    for record in records:
        if not isinstance(record, dict):
            raise ValueError('each point must be an object')
        point_id = record.get('point_id')
        source = record.get('source')
        if not isinstance(point_id, str) or not point_id.strip() or not point_id.isprintable():
            raise ValueError('each point needs a printable point_id')
        if point_id in points:
            raise ValueError(f'duplicate point_id {point_id}')
        if not isinstance(source, str) or not source.strip():
            raise ValueError('each point needs a source')
        coordinate = validate_source_coordinate(record.get('row'), record.get('column'))
        points[point_id] = ObservationPoint(point_id, coordinate, source)
    return tuple(points[key] for key in sorted(points))
