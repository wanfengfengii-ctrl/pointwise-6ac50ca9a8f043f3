from session.stations import StationGrid


def normalize_pins(pins, grid: StationGrid):
    if not isinstance(pins, (list, tuple)):
        raise ValueError('pins must be a list')
    coordinates = set()
    for pin in pins:
        if not isinstance(pin, (list, tuple)) or len(pin) != 2 or not grid.contains(*pin):
            raise ValueError('each pin must be an integer pair within the station grid')
        coordinates.add(tuple(pin))
    return [list(pin) for pin in sorted(coordinates)]


def compose_pins(base_pins, marker_groups):
    coordinates = {tuple(pin) for pin in base_pins}
    for pins in marker_groups:
        coordinates.update(tuple(pin) for pin in pins)
    return [list(pin) for pin in sorted(coordinates)]
