"""Call the OpenAI Responses API with local configuration and a bounded deadline."""

import http.client
import json
import re
import ssl
from dataclasses import dataclass, field
from pathlib import Path
from backend.paths import ROOT
from queue import Empty, SimpleQueue
from threading import BoundedSemaphore, Thread
from time import monotonic

CONFIG_PATH = ROOT / ".private" / "openai.local.json"
OPENAI_HOST = 'api.openai.com'
OPENAI_PATH = '/v1/responses'
CONFIG_LIMIT = 4096
RESPONSE_LIMIT = 128 * 1024
_slots = BoundedSemaphore(2)


@dataclass(frozen=True)
class AISettings:
    """검증한 모델과 인증 키다. 객체 표현에서는 키를 숨겨 로그에 남지 않게 한다."""

    model: str
    api_key: str = field(repr=False)


class AIUnavailable(Exception):
    """호출자가 규칙 검색 안내에 사용할 공개 사유 코드만 지닌다."""


# JSON 중복 키 검사
def unique_object(pairs):
    """JSON 객체를 만들되 중복 키는 모호한 입력으로 거부한다."""
    data = dict(pairs)
    if len(pairs) != len(data):
        raise ValueError('중복된 JSON 키가 있습니다.')
    return data


# AI 설정 파일 읽기
def read_ai_config(path: Path = CONFIG_PATH) -> AISettings | None:
    """정해진 로컬 JSON을 읽는다. 파일 또는 키가 없으면 미설정으로 처리한다.

    메모장 UTF-8 BOM을 허용한다. 크기, 객체 키, 자료형과 안전한 HTTP 헤더 값
    범위를 확인한다. 읽기 실패와 잘못된 형식은 공개 설정 오류로 바꾼다.
    """
    try:
        with path.open('rb') as file:
            raw = file.read(CONFIG_LIMIT + 1)
        if len(raw) > CONFIG_LIMIT:
            raise ValueError
        value = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=unique_object)
        if not isinstance(value, dict) or value.keys() != {'api_key', 'model'}:
            raise ValueError
        key, model = value['api_key'], value['model']
        if not isinstance(model, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}', model):
            raise ValueError
        if not isinstance(key, str) or not re.fullmatch(r'[!-~]{0,512}', key):
            raise ValueError
        return AISettings(model=model, api_key=key) if key else None
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError):
        raise AIUnavailable('config_error') from None


# AI 사용 가능 여부 확인
def ai_status(path: Path = CONFIG_PATH):
    """로컬 설정의 준비 여부만 반환한다. 키의 유효성을 확인하는 외부 요청은 없다."""
    try:
        ready = read_ai_config(path) is not None
    except AIUnavailable:
        return {'available': False, 'reason': 'config_error'}
    return {'available': ready, 'reason': 'ready' if ready else 'unconfigured'}


# 요청 마감까지 남은 시간 계산
def remaining_time(deadline):
    """현재 호출에 남은 초를 구하며 예산이 끝났으면 추가 네트워크 작업을 중단한다."""
    seconds = deadline - monotonic()
    if seconds <= 0:
        raise AIUnavailable('upstream')
    return seconds


# Responses API에 요청 전송
def send_responses(parameters, settings, deadline):
    """검증된 HTTPS로 Responses API에 한 번 요청하고 제한된 응답 바이트를 받는다.

    URL과 경로는 상수다. stdlib HTTPSConnection은 리다이렉트와 재시도를 하지 않는다.
    운영체제 기본 신뢰 저장소로 인증서·이름을 검증하며, 인증 키는 요청 헤더에만 쓴다.
    """
    if settings is None:
        raise AIUnavailable("not_configured")
    payload = json.dumps({**parameters, 'model': settings.model, 'store': False}, ensure_ascii=False).encode('utf-8')
    # 기본 인증서 저장소를 쓰면서 환경의 TLS 세션 키 로그 설정은 상속하지 않는다.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_default_certs(ssl.Purpose.SERVER_AUTH)
    connection = http.client.HTTPSConnection(OPENAI_HOST, timeout=remaining_time(deadline), context=context)
    try:
        connection.connect()
        socket = connection.sock
        socket.settimeout(remaining_time(deadline))
        connection.request('POST', OPENAI_PATH, body=payload, headers={
            'Authorization': f'Bearer {settings.api_key}', 'Content-Type': 'application/json',
            'Accept': 'application/json', 'Accept-Encoding': 'identity',
        })
        socket.settimeout(remaining_time(deadline))
        with connection.getresponse() as response:
            if response.status != 200:
                raise AIUnavailable('upstream')
            if response.length is not None and response.length > RESPONSE_LIMIT:
                raise AIUnavailable('invalid_output')
            body = bytearray()
            # 연결을 닫는 응답은 본문 스트림이 소켓을 유지한다. 마지막 본문 조각을
            # 읽으면 스트림과 소켓이 함께 닫힐 수 있으므로 열린 응답에만 제한 시간을 설정한다.
            while not response.isclosed():
                socket.settimeout(remaining_time(deadline))
                chunk = response.read1(min(8192, RESPONSE_LIMIT + 1 - len(body)))
                if not chunk:
                    break
                body.extend(chunk)
                if len(body) > RESPONSE_LIMIT:
                    raise AIUnavailable('invalid_output')
            # JSON 문자열이 우연히 완성돼 있어도 HTTP가 약속한 본문이 덜 왔다면
            # 성공한 분석으로 취급하지 않는다. 길이 없는 EOF·청크 응답에는 적용하지 않는다.
            if response.length not in (None, 0):
                raise AIUnavailable('upstream')
            return body
    finally:
        connection.close()


# 응답에서 구조화된 조건 추출
def response_conditions(body):
    """완료 상태의 메시지 본문에서 유일한 output_text의 JSON 객체를 찾는다.

    GPT 모델이 함께 제공하는 추론 항목은 건너뛴다. 거절, 미완료, 메시지의
    잘못된 역할·본문·텍스트 수는 유효한 분석 조건으로 사용하지 않는다.
    """
    packet = json.loads(body.decode('utf-8'), object_pairs_hook=unique_object)
    if (not isinstance(packet, dict) or packet.get('status') != 'completed'
            or packet.get('error') is not None or packet.get('incomplete_details') is not None
            or not isinstance(packet.get('output'), list)):
        raise ValueError
    texts = []
    for item in packet['output']:
        if not isinstance(item, dict):
            raise ValueError
        if item.get('type') == 'reasoning':
            continue
        if (item.get('type') != 'message' or item.get('role') != 'assistant'
                or item.get('status') != 'completed' or not isinstance(item.get('content'), list)):
            raise ValueError
        for entry in item['content']:
            if not isinstance(entry, dict) or entry.get('type') != 'output_text' or not isinstance(entry.get('text'), str):
                raise ValueError
            texts.append(entry['text'])
    if len(texts) != 1:
        raise ValueError
    return json.loads(texts[0], object_pairs_hook=unique_object)


# 모델 응답 대기 시간 제한
def bounded_responses(send, time_budget):
    """검색 요청당 한 번 분석한다. 대기열 없이 최대 두 건의 외부 호출만 실행한다.

    DNS나 서버의 느린 응답에도 HTTP 요청은 전체 시간 예산 뒤 규칙으로 돌아간다.
    네트워크 작업이 실제 끝날 때만 자리를 반환하므로 시간 초과가 호출 수를 늘리지 않는다.
    """
    slots = _slots
    if not slots.acquire(blocking=False):
        raise AIUnavailable('busy')
    result = SimpleQueue()
    deadline = monotonic() + time_budget

    # 별도 스레드에서 요청 실행
    def run():
        """작업자와 요청 스레드 사이에는 응답 바이트 또는 공개 실패 코드만 전달한다."""
        try:
            result.put(send(deadline))
        except AIUnavailable as error:
            result.put(error.args[0])
        except (OSError, http.client.HTTPException, ValueError):
            result.put('upstream')
        finally:
            slots.release()

    try:
        Thread(target=run, daemon=True).start()
    except RuntimeError:
        slots.release()
        raise AIUnavailable('busy') from None
    try:
        body = result.get(timeout=remaining_time(deadline))
    except Empty:
        raise AIUnavailable('upstream') from None
    if isinstance(body, str):
        raise AIUnavailable(body)
    return body
