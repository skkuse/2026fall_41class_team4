# SKKU MAP 코드리뷰 안내

[기준 커밋 e65004b](https://github.com/skkuse/2026fall_41class_team4/commit/e65004b7b602a29aa25848268cf486594ded94fd)에서 준비한 서버 실행, 일반·AI 검색, 식당 추천 설명은 그대로 사용할 수 있다. 길안내 설명과 도면 시연은 다음 순서로 갱신한다.

## 1. 같은 건물의 두 경로를 비교한다

| 검색어 | 북문에서 도착할 지점 | 확인할 내용 |
| --- | --- | --- |
| 북문에서 지관까지 | 전면 14008519099, 약 154m | 횡단보도 건너 보도에서 전면 포장로로 진입 |
| 북문에서 지관 정문까지 | 위와 동일 | 지관 정문과 캠퍼스 정문을 구분 |
| 북문에서 지관 북동쪽 출입구까지 | 북동쪽 14008519100, 약 196m | 방향 지정 시 해당 문을 유지 |

전면과 북동쪽은 목적지가 다른 두 경로다. 42m 차이를 동일 목적지에 대한 알고리즘 성능 개선으로 설명하지 않는다. 지관 동쪽 골목에서는 두 지점이 고립돼 있었다. 교차로에 두 점과 세 구간을 추가해 울타리를 가로지르지 않고 기존 보행망에 연결했다.

## 2. 질문이 지도에 표시되는 과정을 따라간다

1. [visitor_repository.py](SKKU_MAP/visitor_repository.py)에서 기숙사 약칭을 등록한다. [visitor_service.py](SKKU_MAP/visitor_service.py)의 `jigwan_front`, `door_direction`, `directional_doors`가 표현을 정리하고 출입구 후보를 찾는다. 사용자가 문을 지정한 경우 출발·도착 요청에 해당 ID를 넣는다.
2. [visitor_routes.py](SKKU_MAP/visitor_routes.py)의 `route`가 요청을 검증한다. `floor_endpoints`는 도면 좌표와 해당 층 복도를 대조한다. 복도 중간이 출발점이나 도착점이면 요청 안에서만 임시 지점을 만들어 구간을 나눈다.
3. [routing.py](SKKU_MAP/routing.py)의 `entrance_state`와 `find_route`가 이용 조건과 경로 비용을 처리한다. 우선순위 큐 기반 다익스트라 탐색은 기존과 같다. 최단은 총거리, 우천은 실외 거리 우선·동률일 때 총거리 순이다. AI가 직접 보행 좌표를 만들지 않는다.
4. [discovery.js](SKKU_MAP/campus_map/discovery.js)에서 건물·층·보기 방향을 선택하고 [floorplan.js](SKKU_MAP/campus_map/floorplan.js)에서 벡터 도면과 표시를 그린다. 6개 동 전체 화면을 시연하던 자료는 공학관별 연결도와 개별 동 화면으로 바꾼다. 61동 2층에서 62동 2층까지 실내로 가는 예시도 확인한다.

## 3. 데이터와 한계를 설명한다

| SQLite 테이블 | 기존 행 | 현재 행 |
| --- | ---: | ---: |
| nodes | 948 | 1,078 |
| edges | 1,017 | 1,079 |
| building_entrances | 23 | 64 |
| indoor_points | 64 | 134 |
| indoor_passages | 59 | 153 |

전체 노드와 실외 보행망에 참여하는 955개 지점은 집계 범위가 다르다. 출입구 64개 중 45개는 1층, 2개는 다른 층, 17개는 층 미지정이다. 거리뷰로 확인한 외부 종점 15곳은 실내 층과 상시 개방을 보장하지 않는다. 도면이 있어도 내부 연결을 확인하지 못한 곳은 문 앞까지 안내할 수 있다.

[plan_entrances.py](SKKU_MAP/data/plan_entrances.py), [science_paths.py](SKKU_MAP/data/science_paths.py), [plan_paths.py](SKKU_MAP/data/plan_paths.py)는 출입구와 도면 경로 구성 근거다. 배포본은 미리 구성한 SQLite를 읽는다. 원본 자료로 재구축할 필요가 없다.

## 4. 팀원이 확인할 테스트

저장소 루트에서 README의 테스트 명령을 실행한다. [test_visitor_routes.py](SKKU_MAP/test_visitor_routes.py)의 `test_jigwan_front_entrance`, `test_east_lane_gps_route`, `test_science_indoor_route_levels`로 목적지·단절 복원·층 선택을 확인한다. [test_routing.py](SKKU_MAP/test_routing.py)의 가상 그래프는 짧은 실외 길과 긴 실내 다리가 있을 때 최단·우천 결과가 달라지는지 검증한다. 모의 AI 응답과 실패 시 대체 처리 테스트는 실시간 모델 응답 품질 평가와 구분한다.
