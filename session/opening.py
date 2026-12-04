from board.storage import start_scene_surface
from session.stations import StationGrid, bind_station


def open_session(store, session_id, station_id, rows, columns):
    grid = StationGrid(rows, columns)
    with store.write() as connection:
        binding = bind_station(connection, session_id, station_id, grid)
        start_scene_surface(connection, station_id, session_id)
        return binding
