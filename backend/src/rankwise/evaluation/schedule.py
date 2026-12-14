"""The order in which the variants of an experiment search.

A search leaves pages in the caches of PostgreSQL and of the processor, which helps the next one if
it reads the same index for the same query. Every variant should therefore follow each of the others
equally often. Rotating a fixed order would not do that: most neighbours stay neighbours.
"""


def variant_order(variants: int, *, query: int, number: int, passes: int) -> tuple[int, ...]:
    """Return the order of the variant numbers for a query in a pass.

    Pass 0 measures quality, and 1 to `passes` measure time. Those go through the rows of a balanced
    Latin square, all queries together, so that any two rows are used equally often or differ by one
    use. A query gets consecutive rows, which are different ones while there are enough.
    """
    rows = _balanced_square(variants)
    step = query if number == 0 else query * passes + number - 1
    return rows[step % len(rows)]


def _balanced_square(size: int) -> list[tuple[int, ...]]:
    """Return orders of 0 to size - 1 that contain every ordered pair of neighbours equally often.

    This is the design of E. J. Williams (1949): count up and down in turns, then shift. Each number
    takes each place once. An odd size also needs every row backwards.
    """
    zigzag = [-(place // 2) - 1 if place % 2 else place // 2 for place in range(size)]
    rows = [tuple((start + offset) % size for offset in zigzag) for start in range(size)]
    if size % 2 and size > 1:
        rows = [row for forward in rows for row in (forward, forward[::-1])]
    return rows
