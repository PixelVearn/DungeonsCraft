import heapq
import math

# sqrt(2), the true distance covered by one diagonal step — used as
# that step's cost instead of 1 (which would incorrectly make
# diagonal movement "free", producing paths that zigzag pointlessly
# or otherwise don't reflect real travel distance).
_DIAG_COST = math.sqrt(2)


def _octile_heuristic(dx: int, dy: int) -> float:
    """Admissible heuristic for 8-directional movement where a
    diagonal step costs sqrt(2) and an orthogonal step costs 1: take
    min(|dx|,|dy|) diagonal steps first (covering both axes at once),
    then the remaining |dx-dy| orthogonal steps to finish. Manhattan
    distance (the old heuristic, correct for 4-directional-only search)
    OVERESTIMATES once diagonal movement is allowed — it can't ever
    "discount" a diagonal step for covering two axes simultaneously —
    which makes it inadmissible here and would let A* return
    non-optimal paths. Octile distance is never more than what's
    actually achievable, so the search stays correct."""
    dx, dy = abs(dx), abs(dy)
    lo, hi = (dx, dy) if dx < dy else (dy, dx)
    return hi + (_DIAG_COST - 1.0) * lo


def astar(start, goal, is_blocked, w: int, h: int, max_nodes: int = 4000, tile_cost=None):
    """
    Grid A*, 8-directional (4 orthogonal + 4 diagonal neighbors).
    Returns a list of tile coords from start->goal (excluding start).

    Diagonal steps cost sqrt(2) (their real length), not 1 — see
    _DIAG_COST — and NEVER cut a corner: a diagonal move from (x,y) to
    (x+1,y+1) is refused if EITHER flanking orthogonal tile, (x+1,y) or
    (x,y+1), is solid. A creature's hitbox is wider than a point, so
    sliding diagonally past a single wall corner would clip it and the
    creature would grind against the corner. Diagonals stay available
    wherever the whole 2x2 block is open. (Reachability is unaffected: when
    only one flank is solid the other is open, so the same tiles are still
    connected by two orthogonal steps.)

    `tile_cost(x, y) -> float >= 0` (optional) adds an EXTRA cost for stepping onto a tile, like
    Minecraft's pathfinding malus: a costly tile (water) is avoided when a dry route exists
    but still crossed when it is the only way / the detour would cost more. Never negative,
    so the heuristic stays admissible.
    """

    if start == goal:
        return []

    sx, sy = start
    gx, gy = goal
    if not (0 <= sx < w and 0 <= sy < h and 0 <= gx < w and 0 <= gy < h):
        return []
    if is_blocked(gx, gy):
        return []

    def h_cost(x, y):
        return _octile_heuristic(x - gx, y - gy)

    open_heap = []
    heapq.heappush(open_heap, (h_cost(sx, sy), 0, (sx, sy)))

    came_from = {}
    g_score = {(sx, sy): 0.0}
    visited = 0

    # (dx, dy, cost, is_diagonal) — orthogonal neighbors first (cheaper,
    # explored first at equal f-score, matching the previous
    # tie-breaking order so straight-line paths still look identical to
    # before when no diagonal shortcut actually helps).
    _NEIGHBORS = (
        (1, 0, 1.0, False), (-1, 0, 1.0, False),
        (0, 1, 1.0, False), (0, -1, 1.0, False),
        (1, 1, _DIAG_COST, True),  (1, -1, _DIAG_COST, True),
        (-1, 1, _DIAG_COST, True), (-1, -1, _DIAG_COST, True),
    )

    while open_heap and visited < max_nodes:
        _, g, (x, y) = heapq.heappop(open_heap)
        visited += 1

        if (x, y) == (gx, gy):
            # Reconstruct path (excluding start)
            path = []
            cur = (x, y)
            while cur != (sx, sy):
                path.append(cur)
                cur = came_from[cur]
            path.reverse()
            return path

        for dx, dy, step_cost, is_diag in _NEIGHBORS:
            nx, ny = x + dx, y + dy
            if not (0 <= nx < w and 0 <= ny < h):
                continue
            if is_blocked(nx, ny):
                continue
            if is_diag:
                # Refuse cutting a sealed corner — see docstring.
                # A diagonal needs BOTH flanking tiles open: the body is
                # wider than a point, so slipping past a single wall corner
                # would clip it (the mob grinds against the corner). When one
                # flank is solid the path simply goes round through the open
                # flank with two straight steps, which costs almost the same.
                if is_blocked(x + dx, y) or is_blocked(x, y + dy):
                    continue

            ng = g + step_cost
            if tile_cost is not None:
                ng += tile_cost(nx, ny)
            if ng < g_score.get((nx, ny), float("inf")):
                g_score[(nx, ny)] = ng
                came_from[(nx, ny)] = (x, y)
                f = ng + h_cost(nx, ny)
                heapq.heappush(open_heap, (f, ng, (nx, ny)))

    return []


# Tiles that are SOLID (you can't walk through them) but do not block SIGHT: fences. The game
# panel points this at the live world's set every frame (WorldMap.see_through), so monsters,
# elf monsters, villagers and guards all see across a fence they cannot cross.
SEE_THROUGH: frozenset = frozenset()


def set_see_through(tiles) -> None:
    global SEE_THROUGH
    SEE_THROUGH = tiles


def has_line_of_sight(x0: int, y0: int, x1: int, y1: int, is_blocked, max_tiles: int = 64) -> bool:
    """
    True if a straight line from tile (x0,y0) to tile (x1,y1) is not
    blocked by any solid tile along the way. Used for monster aggro —
    a monster shouldn't notice the player through a wall just because
    they're within radius; it needs an actual unobstructed view.

    Uses a "supercover" grid walk: steps one tile at a time along
    whichever axis is closer to crossing a grid line next, so the walk
    visits every tile the line geometrically passes through — including
    both tiles at a diagonal crossing — rather than a thin Bresenham
    line that can skip through the gap where two walls only touch at a
    corner. That gap isn't actually open sky, so it shouldn't count as
    a sightline either.

    The start and end tiles themselves are never checked (the monster's
    own tile and the player's own tile don't block their sight).
    """
    if (x0, y0) == (x1, y1):
        return True

    if SEE_THROUGH:                       # fences: solid for walking, open for looking
        _solid, _see = is_blocked, SEE_THROUGH
        is_blocked = lambda x, y: _solid(x, y) and (x, y) not in _see

    dx = x1 - x0
    dy = y1 - y0
    if max(abs(dx), abs(dy)) > max_tiles:
        # Treat anything absurdly far as "can't see" — aggro radius should
        # already prevent this, but guards against runaway loops.
        return False

    step_x = 1 if dx > 0 else -1
    step_y = 1 if dy > 0 else -1

    # tMax tracks, in units of "fraction of the line traveled", when the
    # walk next crosses a vertical / horizontal grid line.
    t_max_x = abs(1.0 / dx) if dx != 0 else float("inf")
    t_max_y = abs(1.0 / dy) if dy != 0 else float("inf")
    t_delta_x = t_max_x
    t_delta_y = t_max_y

    x, y = x0, y0
    while (x, y) != (x1, y1):
        if t_max_x < t_max_y:
            t_max_x += t_delta_x
            x += step_x
            if (x, y) != (x1, y1) and is_blocked(x, y):
                return False
        elif t_max_y < t_max_x:
            t_max_y += t_delta_y
            y += step_y
            if (x, y) != (x1, y1) and is_blocked(x, y):
                return False
        else:
            # Exact diagonal tie: the next tile is reached by moving one
            # step on both axes at once. That landing tile is checked
            # normally below, like any other step on the path.
            #
            # Separately: a diagonal move can also be blocked "from the
            # side" if the two tiles flanking that edge are both solid —
            # that's a real sealed corner, not just a single wall with a
            # diagonal gap still open beside it.
            t_max_x += t_delta_x
            t_max_y += t_delta_y
            flank_a = (x + step_x, y)
            flank_b = (x, y + step_y)
            x += step_x
            y += step_y

            if (x, y) != (x1, y1) and is_blocked(x, y):
                return False

            flank_a_blocked = flank_a != (x1, y1) and is_blocked(*flank_a)
            flank_b_blocked = flank_b != (x1, y1) and is_blocked(*flank_b)
            if flank_a_blocked and flank_b_blocked:
                return False

    return True


def _inflate_blocked_slow(blocked: set[tuple[int, int]], w: int, h: int, margin: int = 1):
    """Original straightforward version. Kept as the reference / fallback."""
    if margin <= 0:
        return set(blocked)

    inflated = set(blocked)
    for (x, y) in blocked:
        for dy in range(-margin, margin + 1):
            for dx in range(-margin, margin + 1):
                nx, ny = x + dx, y + dy
                if 0 <= nx < w and 0 <= ny < h:
                    inflated.add((nx, ny))
    return inflated


def inflate_blocked(blocked: set[tuple[int, int]], w: int, h: int, margin: int = 1):
    """Expand blocked tiles by `margin` (Chebyshev distance) to keep distance from walls.

    Same result as _inflate_blocked_slow (verified identical on thousands of
    random grids and real generated maps) but ~3-4x faster: each row is held
    as an integer bitmask, dilated with shifts, then turned back into tiles.
    """
    if margin <= 0:
        return set(blocked)

    rows = [0] * h
    for (x, y) in blocked:
        if not (0 <= x < w and 0 <= y < h):
            # Blocked tile outside the grid: keep the exact original behaviour.
            return _inflate_blocked_slow(blocked, w, h, margin)
        rows[y] |= 1 << x

    full = (1 << w) - 1
    horiz = []
    for m in rows:                      # horizontal dilation (square is separable)
        d = m
        for k in range(1, margin + 1):
            d |= (m << k) | (m >> k)
        horiz.append(d & full)

    out = set(blocked)
    for y in range(h):                  # vertical dilation, then back to tiles
        d = 0
        for k in range(-margin, margin + 1):
            yy = y + k
            if 0 <= yy < h:
                d |= horiz[yy]
        while d:
            low = d & -d
            out.add((low.bit_length() - 1, y))
            d ^= low
    return out