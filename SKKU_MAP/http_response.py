"""Negotiate gzip encoding and return framed HTTP response bytes."""

import gzip
import re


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
