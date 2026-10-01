def calculate_differential(slope_rating: int, course_rating: float, adjusted_gross_score: int) -> float:
    if slope_rating <= 0:
        return 0.0
    diff = (113.0 / slope_rating) * (adjusted_gross_score - course_rating)
    return round(diff, 1)

def calculate_hole_strokes(course_handicap: int, stroke_index: int) -> int:
    if course_handicap <= 0:
        return 0
    base = course_handicap // 18
    remainder = course_handicap % 18
    extra = 1 if stroke_index <= remainder else 0
    return base + extra

def calculate_course_handicap(handicap_index: float, slope_rating: int, course_rating: float, par: int) -> int:
    if handicap_index is None:
        return 0
    ch = (handicap_index * (slope_rating / 113.0)) + (course_rating - par)
    return round(ch)


def calculate_playing_handicap(course_handicap: int, percentage: float) -> int:
    """Applies game day percentage allowance to Course Handicap."""
    return round(course_handicap * (percentage / 100.0))


def calculate_handicap_index(differentials: list[float], multiplier: float = 1.0):
    n = len(differentials)
    if n == 0:
        return None
    
    if n >= 20:
        sample = sorted(differentials[:20])
        lowest = sample[:8]
    elif n >= 15:
        sample = sorted(differentials[:n])
        lowest = sample[:5]
    elif n >= 10:
        sample = sorted(differentials[:n])
        lowest = sample[:3]
    elif n >= 5:
        sample = sorted(differentials[:n])
        lowest = sample[:2]
    else:
        lowest = differentials[:n]
        
    avg = sum(lowest) / len(lowest)
    return round(avg * multiplier, 1)

def get_lowest_differential_count(total_rounds: int) -> int:
    if total_rounds >= 20:
        return 8
    elif total_rounds >= 15:
        return 5
    elif total_rounds >= 10:
        return 3
    elif total_rounds >= 5:
        return 2
    else:
        return total_rounds