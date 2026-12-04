from dataclasses import dataclass

SOURCE_ROWS = 8
SOURCE_COLUMNS = 8


@dataclass(frozen=True)
class SourceCoordinate:
    row: int
    column: int


def validate_source_coordinate(row, column):
    if type(row) is not int or type(column) is not int:
        raise ValueError('source coordinates must be integers')
    if not (0 <= row < SOURCE_ROWS and 0 <= column < SOURCE_COLUMNS):
        raise ValueError('coordinate outside the source grid')
    return SourceCoordinate(row, column)
