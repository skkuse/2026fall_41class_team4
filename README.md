# SKKU MAP

성균관대학교 자연과학캠퍼스의 시설·호실, 층별 도면, 보행 길안내, 주변 식당과 오늘 학식을 제공하는 소프트웨어공학개론 4조 프로젝트입니다.

## 실행

Python 3.14에서 저장소 루트의 터미널을 엽니다.

```powershell
python -B SKKU_MAP/serve.py --disable-ai
```

실행 창에 표시된 주소를 브라우저에서 엽니다. 지도와 검색은 포함된 SQLite와 지도 자산을 사용합니다. 학교 공식 식단 및 외부 지도에는 인터넷 연결이 필요합니다.

AI 검색을 로컬에서 사용하려면 `SKKU_MAP/openai.example.json`을 같은 폴더의 `openai.local.json`으로 복사해 본인 키를 설정하고, 실행 명령에서 `--disable-ai`를 뺍니다. Hypercorn으로 HTTPS를 구성하는 경우에는 `python -m pip install -r SKKU_MAP/requirements.txt`로 의존성을 설치합니다.

## 구성

| 경로 | 역할 |
| --- | --- |
| `SKKU_MAP/serve.py` | 방문자 지도와 읽기 전용 API 진입점 |
| `SKKU_MAP/visitor_*.py` | 검색·AI 해석·후보 집계·데이터 조회·길안내 응답 |
| `SKKU_MAP/campus_map/` | 방문자 지도와 GPS 상태 화면, 도면 및 웹 자산 |
| `SKKU_MAP/data/` | 실행에 쓰는 SQLite, 지도·시설·식당 참조 자료 |

SQLite는 운영 이력과 원본 자료 목록을 제거한 방문자 전용 사본입니다. 층별 도면은 벡터로 표시합니다. 관리 도구, 촬영 자료, 원본 엑셀, 개인 휴대전화 형식의 식당 연락처, 실제 API 키 및 운영 설정은 묶음에 포함하지 않습니다. OpenStreetMap 지도는 표시용 도형과 표지만 포함합니다.

지도·보행 자료 일부는 OpenStreetMap을 사용합니다. [OpenStreetMap과 ODbL](https://www.openstreetmap.org/copyright) · [Leaflet 라이선스](SKKU_MAP/campus_map/vendor/leaflet/LICENSE) · [성균관대 자연과학캠퍼스 식단](https://www.skku.edu/skku/campus/support/welfare_11_1.do#moreMenu)
