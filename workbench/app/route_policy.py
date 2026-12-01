"""Stable ordering of route estimates; never infer missing durations as zero."""
import math
import re

MODE_LABELS = {'driving': '驾车', 'transit': '公交', 'walking': '步行', 'cycling': '骑行'}
ALIASES = {'car': 'driving', 'taxi': 'driving', '驾车': 'driving', '打车': 'driving', '出租车': 'driving',
           'bus': 'transit', '公交': 'transit', '地铁': 'transit', '公共交通': 'transit',
           'walk': 'walking', '步行': 'walking', 'ride': 'cycling', 'bicycling': 'cycling', '骑行': 'cycling'}
UNITS = {'天': 86400, 'day': 86400, 'days': 86400, 'd': 86400,
         '小时': 3600, '时': 3600, 'hour': 3600, 'hours': 3600, 'hr': 3600, 'hrs': 3600, 'h': 3600,
         '分钟': 60, '分': 60, 'minute': 60, 'minutes': 60, 'min': 60, 'mins': 60, 'm': 60,
         '秒钟': 1, '秒': 1, 'second': 1, 'seconds': 1, 'sec': 1, 'secs': 1, 's': 1}
UNIT_PATTERN = '|'.join(sorted(UNITS, key=len, reverse=True))
NUMBER = r'\d+(?:\.\d+)?'


class NoRouteError(RuntimeError):
    """A successful provider response explicitly reported no usable plan."""


def mode(value='', name=''):
    value = str(value).strip().lower()
    if value in MODE_LABELS:
        return value
    if value in ALIASES:
        return ALIASES[value]
    if not value:
        for words, result in [(('公交', '地铁', '公共交通'), 'transit'), (('驾车', '打车', '出租'), 'driving'),
                              (('步行',), 'walking'), (('骑行',), 'cycling')]:
            if any(word in name for word in words):
                return result
    return value


def number(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        result = float(value)
        return result if math.isfinite(result) and result >= 0 else None
    except (ValueError, TypeError):
        return None


def duration_seconds(value):
    """Historic display strings require units; ranges use their upper estimate."""
    if not isinstance(value, str):
        return None
    value = value.lower().strip()
    value = re.sub(rf'({NUMBER})\s*[-–—~～至到]\s*({NUMBER})\s*({UNIT_PATTERN})',
                   lambda m: str(max(float(m[1]), float(m[2]))) + m[3], value)
    value = re.sub(r'大约|约|预计|左右|\s+', '', value)
    pattern = rf'({NUMBER})\s*({UNIT_PATTERN})'
    found = list(re.finditer(pattern, value))
    if not found or re.sub(pattern, '', value):
        return None
    return sum(float(match[1]) * UNITS[match[2]] for match in found)


def order_routes(routes, preferred=''):
    def key(route):
        seconds = route.get('duration_s')
        return (0 if preferred and mode(route.get('mode'), route.get('name', '')) == preferred else 1,
                seconds is None, seconds if seconds is not None else math.inf)
    return sorted(routes, key=key)
