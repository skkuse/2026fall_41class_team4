"""로컬 개발 서버의 포트 소유권을 한 프로세스로 제한한다.

Windows의 SO_REUSEADDR는 같은 주소의 두 HTTP 서버를 허용할 수 있다.
그 상태에서는 이전 서버의 처리 코드와 새 정적 파일이 섞여 응답할 수 있으므로,
Windows에서는 배타적인 주소 사용을 요청하고 주소 재사용을 끈다.
방문자와 관리자 모두 이 클래스를 사용하고 바인딩 주소는 호출자가 지정한다.
"""

import gzip
import re
import socket
import sys
from http.server import ThreadingHTTPServer
from time import monotonic, sleep


class LoopbackHTTPServer(ThreadingHTTPServer):
    """기존 스레드 HTTP 동작을 유지하면서 Windows 중복 바인딩을 막는다."""

    # Linux 등의 정상 재시작 동작은 유지한다. Windows에서는 아래 배타 옵션과
    # SO_REUSEADDR를 동시에 설정할 수 없으므로 상위 클래스의 주소 재사용을 막는다.
    allow_reuse_address = sys.platform != 'win32'

    # 로컬 서버의 수신 주소 바인딩
    def server_bind(self):
        """listen 전에 Windows 소켓에 배타 옵션을 적용해 두 번째 실행을 거부한다."""
        if sys.platform == 'win32':
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    # 처리한 연결의 소켓 정리
    def shutdown_request(self, request):
        """응답 EOF를 먼저 전달하고 상대의 종료를 제한된 시간 기다린 뒤 소켓을 닫는다.

        Windows 실측 대조군에서는 표준 서버의 즉시 close 뒤 응답을 전송했어도
        클라이언트가 상태줄 대신 10054 재설정을 받았다. 송신 종료 뒤 최소 25ms
        유지한 대조군은 같은 요청을 온전히 받았다. 상대 EOF만 기다리면 중간 계층이
        즉시 EOF를 돌려주는 연결에서 바로 닫힐 수 있으므로 최소 유지도 적용한다.
        전체 종료 대기는 0.4초 이내다. 추가 수신 바이트는 HTTP 요청으로
        해석하지 않으며 핸들러를 다시 실행하지 않는다. 저장을 반복하는 방식도 아니다.
        상대가 종료하지 않아도 시간·바이트 상한에서 닫아 스레드를 붙들지 않는다.
        """
        try:
            request.shutdown(socket.SHUT_WR)
            deadline, remaining = monotonic() + 0.4, 65536
            # 응답은 이미 전송했으며 쓰기·API 호출을 반복하지 않는다. 실측된
            # 종료 시점 차이를 연결 수명에만 적용하고 상대 EOF 뒤에도 보장한다.
            sleep(0.025)
            while remaining and (timeout := deadline - monotonic()) > 0:
                request.settimeout(timeout)
                chunk = request.recv(min(8192, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
        except OSError:
            # 이미 끊긴 연결도 동일하게 정리한다. 응답이나 변경을 재실행하지 않는다.
            pass
        finally:
            self.close_request(request)


# 클라이언트가 지원하는 방식으로 본문 압축
def response_body(body, accept_encoding=''):
    """본문 바이트와 길이·협상 헤더를 반환한다. gzip 금지와 identity 기본을 지킨다.

    명시적 gzip 품질값이 와일드카드보다 우선한다. 잘못된 품질값은 그 코딩을
    쓰지 않는 것으로 처리한다. 원본은 수정하지 않으며 두 표현 모두 Vary를
    제공해 중간 캐시가 서로 다른 표현을 혼동하지 않게 한다.
    """
    qualities = {}
    for entry in accept_encoding.lower().split(','):
        parts = [part.strip() for part in entry.split(';')]
        name = parts[0]
        if not name:
            continue
        quality = 1.0
        if len(parts) > 1:
            match = re.fullmatch(r'q=(0(?:\.\d{0,3})?|1(?:\.0{0,3})?)', parts[1])
            quality = float(match[1]) if match and len(parts) == 2 else 0.0
        # 중복 표기는 낮은 값을 채택해 명시적인 gzip 금지를 덮어쓰지 않는다.
        qualities[name] = min(quality, qualities.get(name, 1.0))
    use_gzip = qualities.get('gzip', qualities.get('*', 0.0)) > 0
    encoded = gzip.compress(body, mtime=0) if use_gzip else body
    headers = [('Content-Length', str(len(encoded))), ('Vary', 'Accept-Encoding')]
    if use_gzip:
        headers.append(('Content-Encoding', 'gzip'))
    return encoded, headers
