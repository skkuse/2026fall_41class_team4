"""Run the SKKU MAP visitor interface and read-only API."""

import argparse
import asyncio
from contextlib import closing, suppress
from functools import lru_cache
from http.server import SimpleHTTPRequestHandler
from ipaddress import IPv4Address, IPv4Network
import json
import logging
from mimetypes import guess_type
from pathlib import Path
import re
import sqlite3
import ssl
from urllib.parse import parse_qs, unquote, urlsplit

from backend.storage.discovery import discovery_data, discovery_script
from backend.dining.cafeteria import today_menu
from backend.ai.client import CONFIG_PATH as AI_CONFIG, ai_status
from backend.paths import ROOT
from backend.storage.repository import DATABASE, campus_map, dataset, get_place, open_database, restaurant_places
from backend.navigation.routes import route
from backend.search.campus import tour
from backend.search.service import search  # [검색 3] search의 정의는 backend/search/service.py에 있다.
from backend.http_server import LoopbackHTTPServer, response_body
from backend.storage.backups import daily_snapshot

WEB = ROOT / "campus_map"
LOGGER = logging.getLogger("skku_map.visitor")
PUBLIC_ASSETS = frozenset("api.js campus-access.js catalogue.js device-location.js discovery-data.js discovery.css discovery.js entrance-evidence.js floorplan.js gps-test.html gps-test.js index.html rectification.js room-evidence.js schematic-coordinates.js sheet-gestures.js student-search.js trace-source.js traces.js vendor/leaflet/leaflet.css vendor/leaflet/leaflet.js visitor-floor-plans.js visitor-tools.js".split())
BUNDLED_PAGES = {"index.html", "gps-test.html"}
INTERNAL_NETWORKS = tuple(IPv4Network(cidr) for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10"))


# 내부 네트워크 주소 여부 판별
def is_internal_address(value):
    try:
        address = IPv4Address(value)
    except ValueError:
        return False
    return any(address in network for network in INTERNAL_NETWORKS)

STYLESHEET = re.compile(rb'<link rel="stylesheet" href="([\w./-]+\.css)">')
DEFERRED_SCRIPT = re.compile(rb'<script defer src="([\w./-]+\.js)"></script>')


class VisitorHTTPServer(LoopbackHTTPServer):  # 요청마다 스레드를 쓰는 기본 서버. 연결은 Visitor가 처리한다.
    request_queue_size = 128


class SnapshotChanged(sqlite3.OperationalError):
    pass


# DB 버전별 지도 검색 데이터 캐시
@lru_cache(maxsize=4)
def live_discovery(db_path, revision):
    with closing(open_database(db_path)) as db:
        db.execute("BEGIN")
        if dataset(db)["source_manifest_sha256"] != revision:
            raise SnapshotChanged("자료가 갱신됐습니다.")
        return discovery_script(discovery_data(db, DATABASE.parent))


# 현재 DB에 맞는 지도 데이터 조회
def current_discovery(db_path):
    for _ in range(3):
        with closing(open_database(db_path)) as db:
            revision = dataset(db)["source_manifest_sha256"]
        try:
            return live_discovery(db_path, revision)
        except SnapshotChanged:
            continue
    raise SnapshotChanged("자료가 갱신 중입니다.")


# 요청한 웹 페이지 구성
def render_page(asset, db_path):
    template = asset.read_bytes()
    assets = tuple(WEB / match.decode("ascii") for pattern in (STYLESHEET, DEFERRED_SCRIPT)
                   for match in pattern.findall(template))
    versions = tuple((path, path.stat().st_mtime_ns) for path in assets)
    discovery = current_discovery(db_path) if asset.name == "index.html" else None
    return bundle_page(template, versions, discovery)


# 템플릿에 최신 정적 자원과 검색 데이터 결합
@lru_cache(maxsize=3)
def bundle_page(template, versions, discovery):
    resources = {path.relative_to(WEB).as_posix().encode("ascii"): path.read_bytes()
                 for path, _ in versions}
    if discovery is not None:
        resources[b"discovery-data.js"] = discovery

    # 스타일시트 참조 치환
    def style(match):
        name = match[1]
        css = resources[name]
        if name == b"vendor/leaflet/leaflet.css":
            css = css.replace(b"url(images/", b"url(vendor/leaflet/images/")
        return b"<style>" + css + b"</style>"

    scripts = []
    for name in DEFERRED_SCRIPT.findall(template):
        body = re.sub(rb"</script", lambda match: b"<\\/" + match[0][2:], resources[name], flags=re.I)
        scripts.append(b"<script>\n" + body + b"\n</script>")

    page = DEFERRED_SCRIPT.sub(b"", STYLESHEET.sub(style, template))
    return page.replace(b"</body>", b"\n".join(scripts) + b"\n</body>", 1)


JSON_TYPE = "application/json; charset=utf-8"


# 값과 상태 코드를 JSON 응답으로 구성
def json_reply(value, status=200):  # [응답 1] 상태 코드, MIME 형식, 본문 바이트 순으로 반환한다.
    return status, JSON_TYPE, json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


# 허용한 정적 파일 읽기
def static_response(path, db_path):
    path = path if path != "/" else "/index.html"  # 첫 화면 GET / 는 index.html을 요청한 것처럼 처리한다.
    asset = WEB / path.lstrip("/")
    if (path.lstrip("/") not in PUBLIC_ASSETS
            or any(part.startswith(".") or "\\" in part for part in path.split("/") if part)
            or not asset.resolve().is_relative_to(WEB)):
        return json_reply({"error": "자료를 찾을 수 없습니다."}, 404)

    try:
        if asset.parent == WEB and asset.name in BUNDLED_PAGES:
            body = render_page(asset, db_path)
        elif asset == WEB / "discovery-data.js":
            body = current_discovery(db_path)
        else:
            body = asset.read_bytes()
    except OSError:
        return json_reply({"error": "자료를 찾을 수 없습니다."}, 404)
    except (sqlite3.Error, KeyError):
        return json_reply({"error": "현재 공개 자료를 읽지 못했습니다."}, 503)

    mime = guess_type(asset.name)[0] or "application/octet-stream"
    if asset.suffix.lower() in {".html", ".css", ".js", ".svg"}:
        mime += "; charset=utf-8"
    return 200, mime, body


# 요청한 장소 상세 정보 조회
def read_place(db, fields, _enable_ai):
    place = get_place(db, fields.get("kind"), int(fields.get("id", "")))
    return (place, 200) if place else ({"error": "장소를 찾을 수 없습니다."}, 404)


# 조회 요청으로 일반 검색 실행
def read_search(db, fields, _enable_ai):
    if not {"q", "kind"} <= fields.keys():
        raise ValueError("검색어와 검색 종류를 입력해 주세요.")

    fields.pop("use_ai", None)
    return search(db, fields), 200


# 요청 본문에서 검색 조건을 꺼내 서비스 호출
def post_search(db, data, enable_ai):  # [검색 2] 필수 키와 서버가 허용한 AI 사용 범위를 확인한다.
    if not {"q", "kind", "use_ai"} <= data.keys():
        raise ValueError("검색어, 검색 종류와 AI 사용 여부를 입력해 주세요.")
    if not enable_ai and data["use_ai"] is True:
        raise PermissionError("이 서버에서는 AI 추천을 사용할 수 없습니다.")

    return search(db, data), 200  # [검색 3] search가 끝나면 (검색 결과, 200)을 호출자에게 돌려준다.


# [검색 1] 서버 시작 전에 함수 참조를 등록한다. 실제로 실행하는 곳은 read_api와 post_api다.
READ_ENDPOINTS = {
    "health": lambda db, _fields, _ai: ({"status": "ok", "dataset": dataset(db)["source_manifest_sha256"]}, 200),
    "map": lambda db, _fields, _ai: (campus_map(db), 200),
    "restaurants": lambda db, _fields, _ai: ({"places": restaurant_places(db)}, 200),
    "cafeteria": lambda _db, fields, _ai: (today_menu(fields.get("meal", "lunch"),
                                                       fields.get("restaurant", "haeeoreum")), 200),
    "tour": lambda db, _fields, _ai: (tour(db), 200),
    "ai/status": lambda _db, _fields, ai: (ai_status(AI_CONFIG) if ai else {"available": False, "reason": "disabled"}, 200),
    "place": read_place,
    "search": read_search,
}

POST_ENDPOINTS = {
    "search": post_search,
    "route": lambda db, data, _ai: (route(db, data), 200)
}


# 조회 API의 경로와 매개변수 처리
def read_api(db, endpoint, query, enable_ai):
    fields = {key: values[0] for key, values in parse_qs(query, max_num_fields=12).items()}
    return READ_ENDPOINTS[endpoint](db, fields, enable_ai)  # GET /api/tour라면 위 표에서 tour를 호출한다.


# JSON 요청을 검사하고 등록된 처리 함수 호출
def post_api(db, endpoint, raw, content_type, enable_ai):
    if not 1 <= len(raw) <= 4096 or content_type.split(";", 1)[0].strip().lower() != "application/json":
        raise ValueError("요청은 4,096바이트 이하의 JSON이어야 합니다.")

    data = json.loads(raw.decode("utf-8"))  # [검색 1] JSON 바이트를 딕셔너리로 변환한다.
    if not isinstance(data, dict):
        raise ValueError("JSON 객체를 입력해 주세요.")

    # search 항목을 꺼내 바로 호출한다. 다음은 post_search.
    return POST_ENDPOINTS[endpoint](db, data, enable_ai)


# 요청 방식과 호스트 및 출처 검사
def request_gate(method, path, host, origin, allowed_host, allowed_origin):  # [요청 2] 통과하면 None, 거절하면 즉시 보낼 오류 응답을 돌려준다.
    if host != [allowed_host]:
        return json_reply({"error": "요청 주소가 올바르지 않습니다."}, 403)
    if method == "POST" and origin != [allowed_origin]:
        return json_reply({"error": "이 페이지에서 시작한 요청만 처리합니다."}, 403)

    if method not in {"GET", "HEAD", "POST"}:
        return json_reply({"error": "지원하지 않는 요청 방식입니다."}, 405)
    if method == "POST" and not path.startswith("/api/"):
        return json_reply({"error": "자료를 찾을 수 없습니다."}, 404)

    if path.startswith("/api/"):
        endpoint = path.removeprefix("/api/")
        if endpoint not in READ_ENDPOINTS and endpoint not in POST_ENDPOINTS:
            return json_reply({"error": "자료를 찾을 수 없습니다."}, 404)
        allowed = POST_ENDPOINTS if method == "POST" else READ_ENDPOINTS
        if endpoint not in allowed:
            return json_reply({"error": "지원하지 않는 요청 방식입니다."}, 405)

    return None


# 정적 파일과 API 요청 분기
def visitor_response(db_path, method, path, query, body, content_type, enable_ai):  # [요청 3] 기본 서버와 ASGI가 여기서 합류한다.
    if not path.startswith("/api/"):
        return static_response(path, db_path)

    endpoint = path.removeprefix("/api/")  # 예: /api/search → search
    try:
        with closing(open_database(db_path)) as db:  # 요청마다 읽기 전용 연결을 열고 블록을 나가면 닫는다.
            db.execute("BEGIN")  # 한 요청의 여러 조회가 같은 시점의 데이터를 보도록 묶는다.

            if method == "POST":  # POST는 JSON 본문, GET과 HEAD는 URL 쿼리를 읽는다.
                result, status = post_api(db, endpoint, body, content_type, enable_ai)
            else:
                result, status = read_api(db, endpoint, query, enable_ai)

        return json_reply(result, status)  # [응답 1] DB 연결을 닫은 뒤 결과를 JSON으로 직렬화한다.
    except PermissionError as error:
        LOGGER.warning("%s %s denied", method, endpoint)
        return json_reply({"error": str(error)}, 403)
    except (ValueError, KeyError, TypeError, OverflowError, RecursionError) as error:
        LOGGER.info("%s %s rejected (%s)", method, endpoint, type(error).__name__)
        return json_reply({"error": str(error)}, 400)
    except sqlite3.Error as error:
        LOGGER.error("%s %s database error (%s)", method, endpoint, type(error).__name__)
        return json_reply({"error": "자료를 읽지 못했습니다."}, 500)


# 브라우저가 허용한 압축 방식 적용
def encode_response(response, accepted):  # [응답 2] 압축 협상을 거쳐 전송할 헤더와 본문을 준비한다.
    status, mime, body = response
    body, headers = response_body(body, ", ".join(accepted))
    return status, headers + [("Content-Type", mime), ("Cache-Control", "no-store, no-transform"),
                              ("X-Content-Type-Options", "nosniff")], body


# 방문자 HTTP 요청 처리 클래스 구성
def visitor_handler(db_path, allowed_host, origin, enable_ai=True, *, internal_http=False):
    class Visitor(SimpleHTTPRequestHandler):  # [시작 2A] DB 경로와 허용 주소를 기억하는 클래스를 만든다.
        protocol_version = "HTTP/1.1"

        # HTTP 접근 로그 처리
        def log_message(self, *args):
            pass

        # 연결 처리 환경 초기화
        def setup(self):
            self.connection = self.request
            self.connection.settimeout(10)
            super().setup()

        # 클라이언트 연결과 예외 처리
        def handle(self):
            if internal_http and not is_internal_address(self.client_address[0]):
                return
            try:
                super().handle()  # 상위 클래스가 HTTP 메서드에 맞는 do_*를 찾는다.
            except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
                self.close_connection = True

        # 요청을 읽고 응답 전송
        def serve_request(self):  # [요청 1A] 아래 do_GET, do_POST 등이 모두 이 메서드를 가리킨다.
            target = urlsplit(self.path)
            path = unquote(target.path)
            gate = request_gate(self.command, path, self.headers.get_all("Host", []),
                                self.headers.get_all("Origin", []), allowed_host, origin)

            raw = b""  # gate가 오류 응답이면 본문 처리와 visitor_response를 건너뛴다.
            if gate is None and self.command == "POST":  # 검사를 통과한 POST만 본문을 읽는다.
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    length = 0
                if 1 <= length <= 4096:
                    raw = self.rfile.read(length)

            response = gate or visitor_response(db_path, self.command, path, target.query, raw,
                                                self.headers.get("Content-Type", ""), enable_ai)

            status, headers, body = encode_response(response, self.headers.get_all("Accept-Encoding", []))
            self.send_response(status)  # [응답 3A] 상태 코드 → 헤더 → 본문 순으로 전송한다.
            for key, value in headers:
                self.send_header(key, value)

            if status >= 400 and self.command not in {"GET", "HEAD"}:
                self.close_connection = True
                self.send_header("Connection", "close")

            self.end_headers()
            if self.command != "HEAD":  # HEAD는 헤더까지만 전송한다.
                self.wfile.write(body)

        do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = serve_request

    return Visitor  # 지금 반환하는 것은 요청 처리 클래스다. 인스턴스는 연결이 올 때 만들어진다.


# 날짜별 DB 백업을 비동기로 실행
async def backup_each_day(db_path, backup_dir):
    while True:
        try:
            if await asyncio.to_thread(daily_snapshot, db_path, backup_dir):
                LOGGER.info("database backup saved")
        except (OSError, sqlite3.Error, ValueError) as error:
            LOGGER.error("database backup failed (%s)", type(error).__name__)
        await asyncio.sleep(3600)


# ASGI 서버용 방문자 앱 구성
def visitor_asgi(db_path, host, origin, enable_ai, backup_dir=None, direct_host=None, lan_ai=False, *, proxy_ai=False):
    # ASGI 이벤트를 받아 HTTP 응답 전송
    async def app(scope, receive, send):  # [요청 1B] Hypercorn이 호출한다. HTTP 이외의 이벤트를 먼저 분리한다.
        if scope["type"] == "lifespan":
            backup = None
            while True:
                event = await receive()
                if event["type"] == "lifespan.startup":
                    if backup_dir:
                        backup = asyncio.create_task(backup_each_day(db_path.resolve(), backup_dir.resolve()))
                    await send({"type": "lifespan.startup.complete"})
                else:
                    if backup:
                        backup.cancel()
                        with suppress(asyncio.CancelledError):
                            await backup
                    await send({"type": "lifespan.shutdown.complete"})
                    return

        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1003})
            return

        method, path = scope["method"], scope["path"]

        # 지정한 요청 헤더 값 조회
        def headers(key):
            return [value.decode("latin-1") for name, value in scope["headers"] if name == key]

        request_host = headers(b"host")  # [요청 2] 접속 방식에 따라 검증할 호스트와 출처를 정한다.
        direct_request = direct_host and request_host == [direct_host]

        if direct_request:
            response = request_gate(method, path, request_host, headers(b"origin"), direct_host, "https://" + direct_host)
        else:
            response = request_gate(method, path, request_host, headers(b"origin"), host, origin)

        body = bytearray()
        if response is None and method == "POST":  # ASGI에서는 여러 이벤트로 나뉜 본문을 합친다.
            try:
                async with asyncio.timeout(10):
                    while True:
                        event = await receive()
                        if event["type"] == "http.disconnect":
                            return
                        fragment = event.get("body", b"")
                        if len(body) + len(fragment) > 4096:
                            response = json_reply({"error": "요청은 4,096바이트 이하여야 합니다."}, 400)
                            break
                        body.extend(fragment)
                        if not event.get("more_body"):
                            break
            except TimeoutError:
                response = json_reply({"error": "요청을 받는 시간이 초과됐습니다."}, 408)

        if response is None:  # 검사를 통과한 요청만 아래에서 visitor_response를 작업 스레드로 넘긴다.
            peer = scope.get("client")
            internal_peer = bool(peer and is_internal_address(peer[0]))
            local_ip_host = direct_host is None and request_host == [host]
            internal_ai = lan_ai and (direct_request or local_ip_host) and internal_peer
            proxied_ai = proxy_ai and request_host == [host] and scope.get("scheme") == "https" and internal_peer

            response = await asyncio.to_thread(visitor_response, db_path, method, path,
                                               scope["query_string"].decode("latin-1"), body,
                                               next(iter(headers(b"content-type")), ""), enable_ai or internal_ai or proxied_ai)

        status, fields, payload = await asyncio.to_thread(encode_response, response, headers(b"accept-encoding"))

        await send({"type": "http.response.start", "status": status,  # [응답 3B] 상태와 헤더를 먼저 보낸다.
                    "headers": [(key.lower().encode("ascii"), value.encode("latin-1")) for key, value in fields]})
        await send({"type": "http.response.body", "body": b"" if method == "HEAD" else payload})

    return app  # [시작 2B] Hypercorn에 넘길 비동기 함수를 반환한다.

# 실행 옵션을 읽고 서버 시작
def main():  # [시작 1] 실행 옵션으로 요청을 받을 서버를 정한다.
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--host")
    parser.add_argument("--cert", type=Path)
    parser.add_argument("--key", type=Path)
    parser.add_argument("--db", type=Path, default=DATABASE)
    parser.add_argument("--disable-ai", action="store_true")
    parser.add_argument("--lan-ai", action="store_true", help="내부망에서 직접 HTTPS 포트에 접속할 때 AI 검색 사용")
    parser.add_argument("--proxy-ai", action="store_true", help="공개 도메인의 내부 HTTPS 프록시 요청에 AI 검색 제공")
    parser.add_argument("--lan-http", action="store_true", help="내부 IPv4 주소에서 방문자 HTTP를 제공")
    parser.add_argument("--asgi", action="store_true", help="Hypercorn에서 인증서로 직접 HTTPS를 제공")
    parser.add_argument("--backup-dir", type=Path, help="직접 HTTPS 서버가 날짜별 백업을 저장할 폴더")

    settings = parser.parse_args()  # 인자 없이 실행하면 127.0.0.1:8765에서 기본 서버를 사용한다.
    if settings.backup_dir and not settings.asgi:
        parser.error("정기 백업은 --asgi와 함께 사용해 주세요.")
    use_tls = bool(settings.cert and settings.key)

    if settings.lan_http:
        try:
            interface = IPv4Address(settings.bind)
        except ValueError:
            parser.error("내부 HTTP는 내부 IPv4 주소를 --bind로 지정해야 합니다.")
        if use_tls or not any(interface in network for network in INTERNAL_NETWORKS):
            parser.error("내부 HTTP는 내부 IPv4 주소에만 사용할 수 있습니다.")

    if (
        bool(settings.cert) != bool(settings.key)
        or (settings.bind not in {"127.0.0.1", "localhost"} and not (use_tls or settings.lan_http))
    ):
        parser.error("외부 요청을 받으려면 인증서와 개인 키가 필요합니다.")

    host = settings.host or f"{settings.bind}:{settings.port}"
    origin = ("https://" if use_tls else "http://") + host
    local_ai = settings.bind in {"127.0.0.1","localhost"} and urlsplit(origin).hostname in {"127.0.0.1","localhost"}
    direct_host = f"{host}:{settings.port}" if ":" not in host and settings.port != 443 else None

    if settings.lan_ai and (not settings.asgi or not use_tls or (not direct_host and host != f"{settings.bind}:{settings.port}") or settings.disable_ai
                            or not is_internal_address(settings.bind)):
        parser.error("내부 AI는 내부 주소의 직접 HTTPS와 전용 포트에서만 사용합니다.")

    if settings.proxy_ai and (not settings.asgi or not use_tls or not direct_host or settings.disable_ai
                              or not is_internal_address(settings.bind)):
        parser.error("프록시 AI는 공개 호스트 이름을 지정한 내부 ASGI HTTPS 원본에서 사용합니다.")

    if settings.asgi:  # [시작 2B] --asgi를 선택하면 이 분기에서 서버를 실행하고 반환한다.
        if not use_tls:
            parser.error("Hypercorn의 직접 HTTPS에는 인증서와 개인 키가 필요합니다.")

        try:
            from hypercorn.asyncio import serve
            from hypercorn.config import Config
        except ImportError:
            parser.error("Hypercorn을 설치해 주세요. python -m pip install -r SKKU_MAP/requirements.txt")

        config = Config()
        config.bind = [f"{settings.bind}:{settings.port}"]
        config.certfile, config.keyfile = str(settings.cert), str(settings.key)
        config.backlog = 128
        config.read_timeout = 20
        config.ssl_handshake_timeout = 10
        config.keep_alive_timeout = 15
        config.errorlog = "-"

        app = visitor_asgi(settings.db, host, origin, local_ai and not settings.disable_ai, settings.backup_dir,
                           direct_host, settings.lan_ai, proxy_ai=settings.proxy_ai)
        asyncio.run(serve(app, config, mode="asgi"))  # Hypercorn이 요청을 받으면 app을 호출한다.
        return

    server = VisitorHTTPServer(
        (settings.bind, settings.port),
        visitor_handler(
            settings.db, host, origin, local_ai and not settings.disable_ai,
            internal_http=settings.lan_http
        )
    )

    if use_tls:  # 기본 서버에서도 인증서와 키를 지정하면 TLS를 사용한다.
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(settings.cert, settings.key)
        server.socket = context.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)

    with server:
        print(origin, flush=True)
        # [시작 3A] 연결을 기다린다. 연결이 오면 Visitor.setup → handle 순으로 진입한다.
        server.serve_forever()


if __name__ == "__main__":  # [시작 0] 이 파일을 직접 실행한 경우에만 main으로 들어간다.
    main()
