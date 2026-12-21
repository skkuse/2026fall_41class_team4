from math import asin, cos, radians, sin, sqrt

# 두 위경도 사이의 구면 거리 계산
def distance(a, b):
    lat1, lon1, lat2, lon2 = map(radians, (*a, *b))
    h = sin((lat2 - lat1) / 2)**2 + cos(lat1) * cos(lat2) * sin((lon2 - lon1) / 2)**2
    return 6371000 * 2 * asin(sqrt(min(1, h)))
