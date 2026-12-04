from dataclasses import dataclass

from observations.coordinates import SOURCE_COLUMNS, SOURCE_ROWS, SourceCoordinate, validate_source_coordinate

SOURCE_CELLS_PER_PIN = 2


@dataclass(frozen=True)
class Viewport:
    top: int
    left: int
    rows: int
    columns: int

    def contains(self, coordinate: SourceCoordinate):
        return (
            self.top <= coordinate.row < self.top + self.rows
            and self.left <= coordinate.column < self.left + self.columns
        )

    def pin_for(self, coordinate: SourceCoordinate):
        if not self.contains(coordinate):
            raise ValueError('coordinate outside the viewport')
        return (
            (coordinate.row - self.top) // SOURCE_CELLS_PER_PIN,
            (coordinate.column - self.left) // SOURCE_CELLS_PER_PIN,
        )


def validate_viewport(record):
    if not isinstance(record, dict):
        raise ValueError('viewport must be an object')
    origin = validate_source_coordinate(record.get('top'), record.get('left'))
    rows = record.get('rows')
    columns = record.get('columns')
    if type(rows) is not int or type(columns) is not int:
        raise ValueError('viewport spans must be integers')
    if not (1 <= rows <= SOURCE_ROWS - origin.row and 1 <= columns <= SOURCE_COLUMNS - origin.column):
        raise ValueError('viewport must have positive spans within the source grid')
    return Viewport(origin.row, origin.column, rows, columns)
