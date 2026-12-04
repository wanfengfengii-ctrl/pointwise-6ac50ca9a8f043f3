from observations.catalog import ObservationCatalog
from observations.revisions import normalize_observation_points


def ingest(store, observation_id, point_records):
    points = normalize_observation_points(point_records)
    with store.write() as connection:
        return ObservationCatalog.append_revision(connection, observation_id, points)
