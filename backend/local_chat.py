"""No-key chat. Resolve exact aggregates locally, then run them through scoped MCP tools."""
from __future__ import annotations

import re

from starlette.concurrency import run_in_threadpool

from backend import live_schema
from backend.chat_host.knowledge import CHANGED, bind_documents, evidence
from backend.chat_host.llm_agent import call_mcp_over_http
from backend.chat_host.packet_store import packet_store
from backend.chat_host.report_tables import displayable
from backend.chat_host.source_line import source_line
from backend.config import mint_app_jwt
from backend.mcp_middleware.discovery import fold
from backend.mcp_middleware.schema_session import SchemaSession

_STUDENTS = {
    'sql': ('SELECT sum(active_student_count) AS student_count FROM org_hierarchy '
            'HAVING count() > 0 LIMIT 1'),
    'explanation': 'Tổng sĩ số các lớp thuộc phạm vi được cấp trong năm học hiện tại.',
    'column_labels': {'student_count': 'Sĩ số học sinh, sinh viên'},
}
_STRUCTURE = re.compile(r'\b(?:bang|cot|khoa ngoai|khoa chinh|schema|ddl|join|fk|pk|luoc do|lien ket|'
                        r'quan he|cau truc|tables?|columns?|keys?|relationships?)\b')
_NUMERIC = re.compile(r'\b(?:bao nhieu|so luong|si so|tong|trung binh|dem|tinh|doanh thu|thong ke|'
                      r'cao nhat|thap nhat|diem so|diem thi|xep hang|danh sach hoc sinh|thong tin hoc sinh|'
                      r'count|sum|avg|top|how many|how much|rows?|ban ghi|du lieu)\b')
_DOC = re.compile(r'^(?:(?:cho (?:minh|toi) (?:biet )?|tra cuu |tim |xem |theo )*)'
                  r'(?:thoi han|thoi gian|han (?:nop|doi|tra)|chinh sach|huong dan|quy (?:dinh|trinh|che)|'
                  r'dieu kien|noi quy|tai lieu|thu tuc|policy|procedure|doi tra|(?:nop don )?phuc khao)\b')
_SPLIT = re.compile(r'\s+(?:và|va|đồng thời|and)\s+|[;?\n,]\s*', re.I)
_NEED_MODEL = 'Câu hỏi này cần API key để phân tích thêm. Bạn có thể thử “Có bao nhiêu học sinh?” ngay tại đây.'
_UNAVAILABLE = 'Không đọc được kết quả trong phạm vi được cấp. Hãy kiểm tra kết nối và quyền truy cập.'


def _plan(message, reader, school):
    if school:
        if fold(message).removesuffix('?').strip() in {
            'co bao nhieu hoc sinh', 'bao nhieu hoc sinh', 'dem hoc sinh', 'tong so hoc sinh',
            'si so hoc sinh', 'tong si so', 'co bao nhieu hoc sinh trong pham vi duoc cap',
        }:
            return _STUDENTS
    elif reader:
        return reader.local_plan(message)
    return None


def _route(message, reader, school, has_docs):
    plan = _plan(message, reader, school)
    if plan or not has_docs or len(message) > 512:
        return plan, None
    # Split only a complete, exact aggregate next to an independent policy question.
    # Never drop an arbitrary qualifier, filter, or third clause to obtain a total.
    parts = _SPLIT.split(message.removesuffix('?'))
    if len(parts) == 2:
        for metric, question in (parts, reversed(parts)):
            if _DOC.match(fold(question)):
                plan = _plan(metric, reader, school)
                if plan:
                    return plan, question.strip()
    text = fold(message)
    if _DOC.match(text) or not (_STRUCTURE.search(text) or _NUMERIC.search(text)):
        return None, message
    return None, None


def _school_result(step):
    if not displayable(step):
        return _UNAVAILABLE, []
    rows = step['structured']['rows']
    count = rows[0].get('student_count')
    if len(rows) != 1 or type(count) is not int or count < 0:
        return _UNAVAILABLE, []
    # Do not copy SQL, ACL diagnostics or middleware traces into the chat.
    table = dict(columns=['student_count'], rows=[{'student_count': count}], row_count=1,
                 explanation=_STUDENTS['explanation'], column_labels=_STUDENTS['column_labels'])
    return f'Tổng sĩ số các lớp bạn được phép xem trong năm học hiện tại là {count}.', [table]


async def _school_tool(request, persona, trace_id, name, args, step):
    return await call_mcp_over_http(
        app=request.app, trace_id=trace_id, jwt_token=mint_app_jwt(persona),
        school_id=','.join(str(s) for s, _ in persona.memberships), tool_name=name,
        arguments=args, step_num=step, debug_inspector=False,
    )


async def _schema_tool(session, name, args):
    result = await session.call_tool(name, args)
    data = result.model_dump(by_alias=True)
    return dict(tool_name=name, structured=data.get('structuredContent'), is_error=data.get('isError', False))


async def local_reply(request, req, persona, connection, reader, *, activity=None):
    message = req.message.strip()
    school = connection is None or connection['kind'] == 'school'
    space, subject = live_schema.document_scope(connection, persona, reader) or (None, None)
    docs = bind_documents(space, subject)
    plan, question = _route(message, reader, school, bool(docs))
    if activity and not (plan and question):
        await activity('thinking_step', dict(step_id='ingress', status='done'))
    session = None
    if connection is not None and (not school or not (plan or question)):
        catalog = reader.catalog if reader else connection['catalog']
        session = await run_in_threadpool(SchemaSession, catalog, reader,
                                          space=space, subject=subject)
    trace_id = None
    steps, answers, tables = [], [], []

    async def update(label, status):
        if activity:
            await activity('thinking_step', dict(public=True, step_id=f'mcp_{len(steps) + 1}',
                                                 status=status, label=label))

    async def invoke(name, args, label):
        nonlocal trace_id
        await update(label, 'running')
        if school:
            if not trace_id:
                trace_id = packet_store.start_trace(source='local_chat', username=persona.username,
                                                    role_code=persona.role_code, summary='MCP cục bộ')
            step = await _school_tool(request, persona, trace_id, name, args, len(steps) + 1)
        else:
            step = await _schema_tool(session, name, args)
        await update(label, 'error' if step['is_error'] else 'done')
        steps.append(step)
        return step

    if plan:
        label = 'Đếm sĩ số các lớp bạn được xem.' if school else 'Tra cứu số liệu theo yêu cầu.'
        step = await invoke('query_data', plan, label)
        if school:
            answer, tables = _school_result(step)
        elif step['is_error']:
            answer = _UNAVAILABLE
        else:
            result = reader.format_local_answer(plan, step['structured'])
            answer, tables = result['answer'], result['tables']
        answers.append(answer)
    if question:
        step = await invoke('search_documents', {'query': question}, 'Tìm tài liệu liên quan đến câu hỏi.')
        data = step.get('structured') or {}
        if step['is_error']:
            answers.append(_UNAVAILABLE)
        elif not await docs.unchanged(data.get('revision'), steps):
            steps.pop()
            answers.append(CHANGED)
        elif not data.get('hits'):
            answers.append('Không tìm thấy nội dung phù hợp trong tài liệu được phép đọc.')
        else:
            for hit in data['hits']:
                snippet = hit['snippet'].strip().lstrip('#').strip()
                answers.append(f"Theo {hit['source']}\n\n{snippet}")
    if not answers:
        label = 'Xem cấu trúc dữ liệu để trả lời câu hỏi.'
        if school and _NUMERIC.search(fold(message)) and not _STRUCTURE.search(fold(message)):
            answers.append(_NEED_MODEL)
        elif session:
            await update(label, 'running')
            answers.append(await run_in_threadpool(session.local_answer, message, school=school))
            await update(label, 'done')
        elif _STRUCTURE.search(fold(message)):
            step = await invoke('describe_data', {}, label)
            names = (step.get('structured') or {}).get('tables')
            answers.append(f"Bạn được phép xem {len(names)} bảng. " + ', '.join(names) if names else _UNAVAILABLE)
        else:
            answers.append(_NEED_MODEL)
    return dict(answer='\n\n'.join(dict.fromkeys(answers)), tables=tables, trace_id=trace_id,
                usage=dict(llm_calls=0, model_calls=0, prompt_tokens=0, completion_tokens=0,
                           total_tokens=0, cached_tokens=0, cache_write_tokens=0, cost_vnd=0),
                llm_provider='MCP', llm_model='Cục bộ', source_line=source_line(steps), **evidence(steps))
