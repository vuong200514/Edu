"""The clean chat on its own port. This is the app to put on a server, not backend.app.

backend.app is a demo console: anyone who can open it can pick a role, mint a token and read raw tables.
This app reuses its chat but publishes only the page, the widget files, one chat route and a health check.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import secrets
import time
from contextlib import asynccontextmanager
from typing import Annotated

import jwt
from fastapi import Depends, FastAPI, HTTPException, Path, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from backend import app as console, live_schema, schema_chat
from backend.chat_host import next_prompt
from backend.chat_host.llm_agent import clear_session, load_session_state, load_tables, questions_today, save_tables
from backend.config import BASE_DIR, DATA_DIR, SCHOOL_SESSION
from backend.mcp_middleware.auth_header import MiddlewareError, school_scope
from backend.school_accounts import accounts
from sdk.assistant_lite import Chat, History, _load_widget

ASSETS = _load_widget(BASE_DIR / 'widget')
PAGES = BASE_DIR / 'web'
LABELS = json.loads((PAGES / 'column-labels.js').read_text(encoding='utf-8').split('=', 1)[1].strip().rstrip(';'))
# A name next to its ID says enough. Flags such as is_missing_ck are for the model.
NAMED = ('classroom', 'subject', 'school', 'student', 'program')
# Words the model uses in SQL aliases, which are always written without accents. Ambiguous ones
# such as nam (year or male) are left out, and one unknown word leaves the alias as it is.
WORDS = {
    'co so': 'cơ sở', 'nam hoc': 'năm học', 'hoc ky': 'học kỳ', 'hoc sinh': 'học sinh', 'sinh vien': 'sinh viên',
    'si so': 'sĩ số', 'giao vien': 'giáo viên', 'cap hoc': 'cấp học', 'trung binh': 'trung bình', 'cuoi ky': 'cuối kỳ',
    'giua ky': 'giữa kỳ', 'ty le': 'tỷ lệ', 'ti le': 'tỷ lệ', 'xep loai': 'xếp loại', 'xep hang': 'xếp hạng',
    'thap nhat': 'thấp nhất', 'cao nhat': 'cao nhất', 'so luong': 'số lượng', 'chenh lech': 'chênh lệch',
    'so': 'số', 'tong': 'tổng', 'hs': 'học sinh', 'sv': 'sinh viên', 'gv': 'giáo viên', 'lop': 'lớp', 'khoi': 'khối',
    'mon': 'môn', 'truong': 'trường', 'dong': 'dòng', 'bai': 'bài', 'diem': 'điểm', 'tb': 'trung bình',
    'dtb': 'điểm trung bình', 'ck': 'cuối kỳ', 'gk': 'giữa kỳ', 'tx': 'thường xuyên', 'hk': 'học kỳ',
    'duoi': 'dưới', 'tren': 'trên', 'tu': 'từ', 'thieu': 'thiếu', 'chua': 'chưa', 'ten': 'tên', 'hang': 'hạng',
}
_WORD = re.compile('|'.join(sorted(WORDS, key=len, reverse=True)) + r'|\d+')
# Averages and exam marks out of ten. The full page draws a bar next to them.
SCORES = {'tx_avg', 'gk', 'ck', 'term_avg', 'dtb_gk', 'dtb_ck', 'avg_ck', 'ck_min', 'min_ck', 'ck_max'}
# The page shares its look with the console, but only these files are published.
STATIC = {name: PAGES / name for name in (
    'fonts.css', 'styles.css', 'chat.css', 'theme.css', 'scene.css', 'shell.css',
    'scene.js', 'shell.js', 'chat-table.js', 'markdown.js', 'chat-page.js')}
STATIC |= {f'fonts/{path.name}': path for path in (PAGES / 'fonts').glob('*.woff2')}
HEADERS = {'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'}
FAILED = 'Chưa trả lời được câu này. Bạn thử lại nhé.'
BLOCKED = 'Tài khoản này chưa được cấp quyền xem dữ liệu.'


COOKIE, COOKIE_HOURS = 'assistant_account', 12
KEY_PATH = DATA_DIR / 'widget_account.key'


def can_switch() -> bool:
    """Demo only: anyone who can open the page may become any account, without a password."""
    return os.getenv('WIDGET_SWITCH_ACCOUNTS') == '1'


def _key() -> bytes:
    """Signs the account cookie. Kept with the chats, so a restart does not sign people out."""
    try:
        handle = os.open(KEY_PATH, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        return KEY_PATH.read_bytes()
    key = secrets.token_hex(32).encode()
    with os.fdopen(handle, 'wb') as file:
        file.write(key)
    return key


def _cookie() -> str:
    """Browsers share cookies between ports, so two servers on one machine need different names."""
    return f'{COOKIE}_{hashlib.sha256(_key()).hexdigest()[:8]}'


def current_user(request: Request) -> str:
    """Who is asking. Replace this with the login of the real site, never with a value from the browser."""
    token = request.cookies.get(_cookie()) if can_switch() else None
    if not token:
        return os.environ['WIDGET_PERSONA']
    try:
        name = jwt.decode(token, _key(), algorithms=['HS256'], audience=COOKIE, options={'require': ['exp', 'sub']})['sub']
    except jwt.InvalidTokenError:
        raise HTTPException(401, 'Phiên tài khoản không hợp lệ.') from None
    account = accounts().get(name)
    if not account or not account.is_active:
        raise HTTPException(401, 'Tài khoản không còn hoạt động.')
    return name


def _usage(user, add=0):
    """Questions left today. None when there is no limit."""
    limit = int(os.getenv('WIDGET_DAILY_QUESTIONS') or 100)
    return dict(limit=limit, left=max(0, limit - questions_today(user, add))) if limit > 0 else None


def _person(account):
    return dict(context=account.username, name=account.full_name, role=account.role_label)


def _reach(grants):
    """What the permission table opens for this account, in a few words."""
    if any(g.grant_level == 'GROUP' for g in grants):
        return 'Toàn hệ thống'
    schools = {g.school_id for g in grants if g.grant_level == 'SCHOOL'}
    if len(schools) > 1:
        return f'{len(schools)} cơ sở'
    names = list(dict.fromkeys(g.classroom_name or g.moving_group_name or g.program_name or g.school_name for g in grants))
    return ', '.join(names[:3]) + (f' và {len(names) - 3} mục khác' if len(names) > 3 else '')


@asynccontextmanager
async def lifespan(_app):
    await run_in_threadpool(console.engine.ensure_initialized)
    # Only accounts from the verified IAM snapshot, the same list the console uses.
    user = (await run_in_threadpool(accounts)).get(os.getenv('WIDGET_PERSONA', ''))
    if not user or not user.is_active:
        raise RuntimeError('Đặt WIDGET_PERSONA trong .env thành một tài khoản đang hoạt động, ví dụ gv_thilan.')
    if can_switch():
        _key()
    await console.documents.start()
    try:
        yield
    finally:
        await console.documents.stop()


app = FastAPI(title='Trợ lý học vụ', lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.exception_handler(RequestValidationError)
async def invalid(_request, _error):
    return JSONResponse({'detail': 'Yêu cầu không hợp lệ.'}, 422)


def _label(column, given=None):
    plain = column.replace('_', ' ').strip().lower()
    # A label that only repeats the alias, still without accents, is no label.
    if given and given.strip().lower() not in (plain, column.lower()):
        return given
    if column in LABELS:
        return LABELS[column]
    if re.fullmatch(rf'(?:{_WORD.pattern})(?: (?:{_WORD.pattern}))*', plain):
        plain = re.sub(rf'\b(?:{_WORD.pattern})\b', lambda m: WORDS.get(m[0], m[0]), plain)
    return plain[:1].upper() + plain[1:]


def _table(table):
    rows = table['rows']
    names = list(table.get('columns') or rows[0])
    labels = table.get('column_labels') or {}
    hidden = {f'{n}_id' for n in NAMED if f'{n}_name' in names}
    hidden |= {c for c in names if c.startswith(('is_', 'has_')) and c not in labels}
    hidden |= {c for c in names if all(r.get(c) in (None, '') for r in rows)}
    names = [c for c in names if c not in hidden] or names

    # The same number of decimals down a column, two at most.
    digits = {c: max([len(f'{r[c]:.2f}'.rstrip('0').split('.')[1]) for r in rows if isinstance(r.get(c), float)] or [0])
              for c in names}

    def text(column, value):
        if value is None or value == '':
            return '—'
        if isinstance(value, bool):
            return 'Có' if value else 'Không'
        if column == 'term_id' and str(value) in ('1', '2'):
            return f'HK{value}'
        if isinstance(value, float):
            return f'{value:.{digits[column]}f}'.replace('.', ',')
        return json.dumps(value, ensure_ascii=False, default=str) if isinstance(value, (dict, list)) else str(value)

    return dict(columns=[_label(c, labels.get(c)) for c in names],
                rows=[[text(c, r.get(c)) for c in names] for r in rows],
                scores=[i for i, c in enumerate(names) if c in SCORES])


def _public(result):
    """Only what a reader needs. No SQL, tokens, trace IDs, model names or tool steps."""
    answer = result['answer']
    value = dict(answer=BLOCKED if answer.startswith('🛑') else answer,
                 tables=[_table(t) for t in result.get('tables') or [] if t.get('rows')],
                 choices=result.get('choices') or [])
    # A single figure that the answer already states needs no table.
    value['tables'] = [t for t in value['tables'] if len(t['rows']) > 1 or len(t['columns']) > 1
                       or not re.search(rf'(?<![\d.,]){re.escape(t["rows"][0][0])}(?![\d]|[.,]\d)', answer)]
    # One row of totals next to a real list is the model checking itself, not the answer.
    if any(len(t['rows']) > 1 for t in value['tables']):
        value['tables'] = [t for t in value['tables'] if len(t['rows']) > 1]
    return value


def _request(user, session, message=''):
    return console.ChatRequest(persona=user, session_id=session, message=message, debug_inspector=False,
                               llm_api_key=os.getenv('WIDGET_API_KEY', ''))


async def _ask(request, user, body, emit=None):
    req = _request(user, body.session_id, body.message)
    # The chat calls its tools through the console app, which stays inside this process.
    inner = Request({**request.scope, 'app': console.app}, request.receive)
    # One server-side session per reader and chat, so its verified scope can be reused.
    token = SCHOOL_SESSION.set(f'{user}:{body.session_id}')
    try:
        result = await console._dispatch_chat(inner, req, emit)
        value = _public(result)
        if value['tables'] and result.get('trace_id'):
            await run_in_threadpool(save_tables, body.session_id, result['trace_id'], value['tables'])
        value['usage'] = await run_in_threadpool(_usage, user, 1)  # Only answered questions count.
        return value
    finally:
        SCHOOL_SESSION.reset(token)


def _history(user, session):
    turns, messages = [], load_session_state(session, user)[0]
    tables = load_tables(session)
    for asked, answered in zip(messages[::2], messages[1::2]):
        shown = _public(dict(answer=answered['content'], choices=answered['meta'].get('choices')))
        turns.append(dict(shown, message=asked['content'], tables=tables.get(answered['trace_id'], [])))
    return dict(context=user, turns=turns[-20:])


def _event(kind, value):
    return f'event: {kind}\ndata: {json.dumps(value, ensure_ascii=False)}\n\n'


@app.post('/api/assistant/chat')
async def chat(body: Chat | History, request: Request, user: str = Depends(current_user)):
    live_schema._owner(request)  # Refuse requests sent from another site's page.
    if isinstance(body, History):
        return JSONResponse(await run_in_threadpool(_history, user, body.session_id), headers=HEADERS)
    usage = await run_in_threadpool(_usage, user)
    if usage and not usage['left']:
        raise HTTPException(429, f"Bạn đã dùng hết {usage['limit']} lượt hỏi hôm nay. Lượt mới có lúc 0 giờ.")
    if not body.stream:
        try:
            return JSONResponse(dict(await _ask(request, user, body), context=user), headers=HEADERS)
        except Exception:
            raise HTTPException(502, FAILED) from None

    async def events():
        queue = asyncio.Queue()

        async def progress(kind, data):
            # PublicProgress already removed SQL, names and figures. No other console event leaves the server.
            if kind == 'thinking_step' and data.get('label'):
                text = str(data['label'])[:160]
                if data.get('status') == 'running':
                    await queue.put(('status', {'text': text}))
                await queue.put(('step', {'id': data['step_id'], 'state': data['status'], 'text': text}))

        async def work():
            try:
                result = await _ask(request, user, body, progress)
                await queue.put(('delta', {'text': result['answer']}))
                for table in result['tables']:
                    await queue.put(('table', table))
                if result['choices']:
                    await queue.put(('choices', {'items': result['choices']}))
                await queue.put(('done', {'usage': result['usage']}))
            except Exception:
                await queue.put(('error', {'message': FAILED}))

        task = asyncio.create_task(work())
        try:
            yield _event('start', {'context': user})
            while True:
                kind, value = await queue.get()
                yield _event(kind, value)
                if kind in ('done', 'error'):
                    return
        finally:
            task.cancel()

    return StreamingResponse(events(), media_type='text/event-stream', headers=HEADERS)


class Next(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    session_id: str = Field(pattern=r'^[a-zA-Z0-9_-]{1,96}$')
    # Questions sent by accepting a suggestion, which say nothing about how this person writes.
    picked: list[Annotated[str, Field(max_length=4000)]] = Field(default=[], max_length=40)


@app.post('/api/assistant/next')
async def following(body: Next, request: Request, user: str = Depends(current_user)):
    """Text to offer in the question box. Null means there is no AI, so the page uses its samples."""
    live_schema._owner(request)
    messages = (await run_in_threadpool(load_session_state, body.session_id, user))[0]
    model = schema_chat._model(_request(user, body.session_id))
    text = await next_prompt.guess(messages, model, body.picked) if model else None
    return JSONResponse({'text': text}, headers=HEADERS)


@app.delete('/api/assistant/chat/{session}')
def forget(request: Request, session: str = Path(pattern=r'^[a-zA-Z0-9_-]{1,96}$'), user: str = Depends(current_user)):
    live_schema._owner(request)
    load_session_state(session, user)  # Refuses a chat of someone else.
    clear_session(session)
    return {'cleared': True}


@app.get('/api/assistant/me')
def me(user: str = Depends(current_user)):
    return JSONResponse(dict(_person(accounts()[user]), can_switch=can_switch(), usage=_usage(user)), headers=HEADERS)


class Switch(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    username: str = Field(pattern=r'^[\w.-]{1,128}$')


@app.get('/api/assistant/accounts')
def choices(request: Request):
    live_schema._owner(request)
    if not can_switch():
        raise HTTPException(404)
    try:
        current = current_user(request)
    except HTTPException:
        current = None  # A stale cookie must not stop someone from choosing again.
    return JSONResponse(dict(current=current, items=[_person(a) for a in accounts().values() if a.is_active]), headers=HEADERS)


@app.post('/api/assistant/account')
def switch(body: Switch, request: Request):
    live_schema._owner(request)
    if not can_switch():
        raise HTTPException(404)
    account = accounts().get(body.username)
    if not account or not account.is_active:
        raise HTTPException(404, 'Không có tài khoản này.')
    # The same checks as a question: signed JWT, permission table, then the row policies of this reader.
    token = SCHOOL_SESSION.set(f'{account.username}:switch:{secrets.token_urlsafe(12)}')
    try:
        scope = school_scope(account)
    except MiddlewareError as error:
        if error.http_status == 403:
            raise HTTPException(403, BLOCKED) from None
        raise HTTPException(503, 'Chưa xác minh được quyền của tài khoản này.') from None
    finally:
        SCHOOL_SESSION.reset(token)
    answer = JSONResponse(dict(_person(account), can_switch=True, reach=_reach(scope.grants), usage=_usage(account.username)), headers=HEADERS)
    value = jwt.encode(dict(sub=account.username, aud=COOKIE, exp=int(time.time()) + COOKIE_HOURS * 3600), _key(), 'HS256')
    answer.set_cookie(_cookie(), value, max_age=COOKIE_HOURS * 3600, path='/api/assistant', httponly=True,
                      samesite='strict', secure=request.url.scheme == 'https')
    return answer


@app.get('/static/{name:path}')
def static(name: str):
    if name not in STATIC:
        raise HTTPException(404)
    return FileResponse(STATIC[name], headers={'X-Content-Type-Options': 'nosniff', 'Cache-Control': 'no-cache'})


@app.get('/widget/v1/{name}')
def asset(name: str):
    if name not in ASSETS:
        raise HTTPException(404)
    content, kind = ASSETS[name]
    return Response(content, media_type=kind, headers={'X-Content-Type-Options': 'nosniff', 'Cache-Control': 'no-cache'})


@app.get('/')
def page():
    return FileResponse(PAGES / 'chat.html')


@app.get('/nhung-thu')
def sample():
    return FileResponse(PAGES / 'widget-demo.html')


@app.get('/healthz')
def healthy():
    return {'ready': True}
