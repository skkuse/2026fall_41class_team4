import json

DATASET_KEY = "indoor_segment_endpoints"
INDUSTRY_SECOND_FLOOR_ENTRANCE = 95085001


# 구간 양끝에 해당하는 건물과 층 확인
def segment_endpoints(data, origin, destination):
    if origin != destination:
        start, end = str(origin), str(destination)
        for network in json.loads(data.get(DATASET_KEY, "[]")):
            if start in network and end in network:
                return network[start], network[end]
    return None
