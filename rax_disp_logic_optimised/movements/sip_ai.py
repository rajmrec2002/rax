"""
Read a SIP (often a scanned image) into a station model with Claude.  Optional and off by default.

The drawing is sent to Anthropic's API, so this runs only when the server owner switches it on:
    RAX_SIP_AI=1   and API credentials for the Anthropic SDK (ANTHROPIC_API_KEY, ...)
and needs:  pip install "rax-logic[ai]"   (anthropic, pypdfium2, pillow).

The page is rendered at full resolution and sent as an overview plus overlapping tiles, so small
rotated chainage text stays legible.  The answer is constrained to the station-model JSON schema
and checked with model.validate(); the result is a draft for the engineer to check.
"""

import base64
import io
import json
import os
import re
from typing import Callable, Dict, List, Optional

from . import model as M

MODEL = 'claude-opus-5-5'
TILE = 1400          # tile size in pixels (the API scales larger images down)
OVERLAP = 150
DPI = 200


def enabled() -> bool:
    if os.environ.get('RAX_SIP_AI', '').strip().lower() not in ('1', 'yes', 'true', 'on'):
        return False
    try:
        import anthropic  # noqa: F401
        import pypdfium2  # noqa: F401
        from PIL import Image  # noqa: F401
    except ImportError:
        return False
    return True


def why_disabled() -> str:
    if os.environ.get('RAX_SIP_AI', '').strip().lower() not in ('1', 'yes', 'true', 'on'):
        return ('Reading a scanned SIP with Claude is off on this server. It sends the drawing to Anthropic\'s API; '
                'the server owner can switch it on with RAX_SIP_AI=1 and an Anthropic API key.')
    return 'Install the AI extras on the server: pip install "rax-logic[ai]" (anthropic, pypdfium2, pillow).'


def prompt() -> str:
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'sip_prompt.md'), encoding='utf-8') as f:
        return f.read()


def render_tiles(path: str, page: int = 1, dpi: int = DPI) -> List[bytes]:
    """PNG overview + overlapping full-resolution tiles (left to right, top to bottom); blank tiles left out."""
    import pypdfium2 as pdfium
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = None
    pdf = pdfium.PdfDocument(path)
    if not 1 <= page <= len(pdf):
        raise ValueError(f'{os.path.basename(path)} has {len(pdf)} page(s); page {page} asked for')
    img = pdf[page - 1].render(scale=dpi / 72).to_pil().convert('L')
    W, H = img.size

    def png(im) -> bytes:
        b = io.BytesIO()
        im.save(b, 'PNG', optimize=True)
        return b.getvalue()

    over = img.copy()
    over.thumbnail((1568, 1568))
    out = [png(over)]
    step = TILE - OVERLAP
    ys = list(range(0, max(H - OVERLAP, 1), step))
    xs = list(range(0, max(W - OVERLAP, 1), step))
    for x in xs:
        for y in ys:
            t = img.crop((x, y, min(x + TILE, W), min(y + TILE, H)))
            dark = sum(t.point(lambda v: 255 if v < 128 else 0).histogram()[255:])
            if dark < 0.002 * t.size[0] * t.size[1]:
                continue
            out.append(png(t))
    if len(out) > 100:
        raise ValueError(f'the drawing gives {len(out)} images; at most 100 can be sent in one request - '
                         'send the page with the yard only, or a lower resolution')
    return out


def _json_from(text: str) -> Dict:
    text = text.strip()
    m = re.search(r'\{.*\}', text, re.S)
    if not m:
        raise ValueError('the answer holds no JSON')
    return json.loads(m.group(0))


def read_sip(path: str, page: int = 1, station: str = '', client=None, progress: Optional[Callable[[str], None]] = None) -> Dict:
    """Ask Claude for the station model of a SIP.  `client` can be given (tests); otherwise the SDK's default."""
    say = progress or (lambda s: None)
    if client is None:
        if not enabled():
            raise RuntimeError(why_disabled())
        import anthropic
        client = anthropic.Anthropic()
    say('Rendering the drawing')
    tiles = render_tiles(path, page)
    content: List[Dict] = []
    for i, data in enumerate(tiles):
        content.append({'type': 'text', 'text': 'Overview of the whole sheet:' if i == 0 else f'Tile {i} of {len(tiles) - 1}:'})
        content.append({'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/png',
                                                    'data': base64.standard_b64encode(data).decode('ascii')}})
    content.append({'type': 'text', 'text': f'Station: {station or "as written on the drawing"}. Build the station model.'})
    req = dict(model=MODEL, max_tokens=64000, system=prompt(),
               thinking={'type': 'adaptive'},
               output_config={'effort': 'high', 'format': {'type': 'json_schema', 'schema': M.SCHEMA}},
               betas=['server-side-fallback-2026-07-01'], fallbacks='default',
               messages=[{'role': 'user', 'content': content}])
    say(f'Reading the drawing with Claude ({len(tiles)} images; this can take several minutes)')
    try:
        import anthropic
        bad_request = anthropic.BadRequestError
    except ImportError:              # a test client without the SDK
        bad_request = ()
    try:
        with client.beta.messages.stream(**req) as stream:
            msg = stream.get_final_message()
    except bad_request as e:         # e.g. a schema the API will not take: ask for plain JSON instead
        if 'schema' not in str(e).lower() and 'output_config' not in str(e).lower():
            raise
        req['output_config'] = {'effort': 'high'}
        with client.beta.messages.stream(**req) as stream:
            msg = stream.get_final_message()
    if msg.stop_reason == 'refusal':
        raise RuntimeError('Claude declined to read this drawing')
    if msg.stop_reason == 'max_tokens':
        raise RuntimeError('the answer was cut off (too long); send only the page with the yard')
    text = next((b.text for b in msg.content if getattr(b, 'type', '') == 'text'), '')
    m = _json_from(text)
    m['format'], m['version'] = M.FORMAT, M.VERSION
    m.setdefault('notes', []).insert(0, f'read from {os.path.basename(path)} p.{page} by {MODEL}; check every value against the drawing')
    problems = M.validate(m)
    if problems:
        m['questions'] = m.get('questions', []) + ['model check: ' + p for p in problems]
    return m
