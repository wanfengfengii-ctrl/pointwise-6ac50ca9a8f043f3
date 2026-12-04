import json
from dataclasses import asdict, dataclass

from board.composition import compose_pins
from board.markers import read_marker_pins
from board.storage import read_installed_base


@dataclass(frozen=True)
class Display:
    station_id: str
    session_id: str
    approval_id: str | None
    sequence: int
    pins: list

    def to_record(self):
        return asdict(self)


def display(store, station_id):
    with store.read() as connection:
        surface = read_installed_base(connection, station_id)
        markers = read_marker_pins(connection, surface['session_id'])
        pins = compose_pins(json.loads(surface['base_pins']), markers)
        return Display(station_id, surface['session_id'], surface['approval_id'], surface['sequence'], pins)
