from dataclasses import asdict, dataclass

from layout.projection import PinProvenance, project_points
from layout.viewport import Viewport, validate_viewport
from observations.catalog import ObservationCatalog
from observations.revisions import normalize_observation_points


@dataclass(frozen=True)
class Proof:
    observation_version: str
    point_ids: tuple[str, ...]
    viewport: Viewport
    provenance: tuple[PinProvenance, ...]

    def to_record(self):
        return {
            'observation_version': self.observation_version,
            'point_ids': list(self.point_ids),
            'viewport': asdict(self.viewport),
            'pins': [list(group.pin) for group in self.provenance],
            'sources': [group.to_record(self.observation_version) for group in self.provenance],
        }

    @classmethod
    def from_record(cls, record):
        groups = tuple(
            PinProvenance(tuple(entry['pin']), normalize_observation_points(entry['points']))
            for entry in record['sources']
        )
        return cls(
            record['observation_version'], tuple(record['point_ids']), Viewport(**record['viewport']), groups
        )


def build_proof(connection, observation_version, point_ids, viewport_record):
    viewport = validate_viewport(viewport_record)
    observation = ObservationCatalog.get_revision(connection, observation_version)
    if not isinstance(point_ids, list) or any(not isinstance(key, str) for key in point_ids):
        raise ValueError('point_ids must be a list of point identifiers')
    if len(set(point_ids)) != len(point_ids):
        raise ValueError('point_ids must be unique')
    by_id = {point.point_id: point for point in observation.points}
    missing = sorted(set(point_ids) - by_id.keys())
    if missing:
        raise ValueError(f'point selection contains unknown identifiers: {missing}')
    selection = tuple(sorted(point_ids))
    groups = project_points((by_id[key] for key in selection), viewport)
    return Proof(observation.version, selection, viewport, groups)
