import json

from observations.revisions import ObservationRevision, normalize_observation_points


class ObservationCatalog:
    @staticmethod
    def initialize(connection):
        connection.execute('''
            CREATE TABLE IF NOT EXISTS observation_revisions (
                version TEXT PRIMARY KEY,
                observation_id TEXT NOT NULL,
                revision INTEGER NOT NULL,
                points TEXT NOT NULL,
                UNIQUE (observation_id, revision)
            )
        ''')

    @staticmethod
    def append_revision(connection, observation_id, points):
        row = connection.execute(
            'SELECT COALESCE(MAX(revision), 0) FROM observation_revisions WHERE observation_id = ?',
            (observation_id,),
        ).fetchone()
        revision = ObservationRevision(observation_id, row[0] + 1, points)
        connection.execute(
            'INSERT INTO observation_revisions (version, observation_id, revision, points) VALUES (?, ?, ?, ?)',
            (revision.version, observation_id, revision.revision,
             json.dumps([point.to_record() for point in points])),
        )
        return revision

    @staticmethod
    def get_revision(connection, version):
        row = connection.execute(
            'SELECT observation_id, revision, points FROM observation_revisions WHERE version = ?',
            (version,),
        ).fetchone()
        if row is None:
            raise KeyError(f'unknown observation version {version}')
        return ObservationRevision(
            row['observation_id'], row['revision'], normalize_observation_points(json.loads(row['points']))
        )
