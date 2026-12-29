"""Offline checks of public progress from model arguments through the chat SSE route."""
from contextlib import ExitStack
from copy import deepcopy
import json
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

import httpx
from openai.types.chat import ChatCompletion

from backend.analytics_engine import engine
from backend.app import app
from backend.chat_host import llm_agent as host, progress, providers
from backend.chat_host.application import PublicProgress
from backend.chat_host.report_summary import FINISH
from backend.mcp_middleware import auth_header as auth
from backend.test_school_session import Source


LOOKUP = 'Đối chiếu điểm giữa kỳ và cuối kỳ.'
SUMMARY = 'Tổng hợp kết quả theo học kỳ.'
ANSWER = 'Đã đối chiếu kết quả học tập.'
KEY = 'offline-key-for-progress-tests'
PRIVATE = 'PRIVATE_REASONING_SENTINEL'
QUERY = dict(sql='SELECT count() AS student_count FROM subject_scores',
             explanation='Thống kê số học sinh có điểm.')
FINAL = dict(answer=ANSWER, tables=[1])


def completion(name, args):
    function = dict(name=name, arguments=json.dumps(args, ensure_ascii=False))
    message = dict(role='assistant', reasoning_content=PRIVATE,
                   tool_calls=[dict(id='call_' + name, type='function', function=function)])
    return ChatCompletion(id='offline', model='gpt-4o-mini', created=0, object='chat.completion',
                          choices=[dict(index=0, message=message, finish_reason='tool_calls')],
                          usage=dict(prompt_tokens=20, completion_tokens=7, total_tokens=27))


def public_steps(events):
    return [data for kind, data in events if kind == 'thinking_step']


class ProviderProgressTests(IsolatedAsyncioTestCase):
    def test_labels_name_the_work_without_a_pronoun(self):
        for lead in ('Mình đang ', 'mình đang ', 'Tôi đang ', 'Chúng tôi đang ', 'Đang ', 'Mình ', ''):
            self.assertEqual(progress.clean(lead + 'đối chiếu điểm giữa kỳ.'), 'Đối chiếu điểm giữa kỳ.')

    async def run_provider(self, provider, events):
        tools = deepcopy([*host.tools_for_tables(['subject_scores']), FINISH])
        original = deepcopy(tools)
        step = dict(step=1, structured={'rows': [{'student_count': 53117}]})
        invoke = AsyncMock(return_value=step)
        answer, steps, usage = await providers.run_model(
            provider=provider, invoke=invoke, compact=Mock(return_value='{}'), packet_store=Mock(),
            trace_id='offline', system_prompt='', scope_note='', tool_specs=tools, history=[],
            message='Đối chiếu điểm học kỳ', api_key=KEY, model_name='gpt-4o-mini', base_url='',
            emit=lambda kind, data: events.append((kind, data)))
        self.assertEqual(tools, original)
        invoke.assert_awaited_once_with('query_data', QUERY, 1)
        self.assertEqual((answer, steps, usage['result_ids']), (ANSWER, [step], [1]))
        self.assertEqual((usage['model_calls'], usage['prompt_tokens'], usage['completion_tokens']), (2, 40, 14))
        self.assertNotIn('progress', usage)
        for text in (LOOKUP, SUMMARY, PRIVATE):
            self.assertNotIn(text, str(usage))
        self.assertNotIn(PRIVATE, str(public_steps(events)))

    async def test_required_only_in_model_schema_and_optional_in_legacy_responses(self):
        for current in (True, False):
            with self.subTest(progress=current), patch('openai.AsyncOpenAI') as client:
                events = []
                query = dict(progress=LOOKUP, **QUERY) if current else QUERY
                final = dict(progress=SUMMARY, **FINAL) if current else FINAL
                create = client.return_value.chat.completions.create = AsyncMock(side_effect=[
                    completion('query_data', query), completion('finish', final)])
                await self.run_provider('openai', events)
                self.assertEqual(create.await_count, 2)
                schemas = {t['function']['name']: t['function']['parameters']
                           for t in create.await_args_list[0].kwargs['tools']}
                self.assertIn('finish', schemas)
                self.assertIn('query_data', schemas)
                for schema in schemas.values():
                    self.assertIn('progress', schema['required'])
                    self.assertEqual(schema['properties']['progress']['type'], 'string')
                if current:
                    labels = [(s['step_id'], s['label']) for s in public_steps(events)]
                    self.assertIn(('mcp_1', LOOKUP), labels)
                    self.assertIn(('finish', SUMMARY), labels)
                else:
                    self.assertEqual(public_steps(events), [])

    async def test_private_or_unmarked_model_actions_are_silent(self):
        events = []
        activity = PublicProgress(lambda kind, data: events.append((kind, data)))
        for step_id, status in [('model', 'running'), ('mcp_1', 'running'), ('mcp_1', 'done'), ('finish', 'done')]:
            data = dict(step_id=step_id, status=status, label=LOOKUP)
            await activity('thinking_step', dict(data, public=True), private=True)
            await activity('thinking_step', dict(data, public=False))
            await activity('thinking_step', data)
        self.assertEqual(events, [])
        await activity('thinking_step', dict(step_id='model', status='running', label=LOOKUP, public=True))
        self.assertEqual([s['label'] for s in public_steps(events)], [LOOKUP])

    def test_fragment_never_publishes_partial_malformed_or_private_text(self):
        for fragment in (
            '{"progress":"Tra cứu',
            '{"progress":"' + LOOKUP + '"invalid',
            '{"progress":["' + LOOKUP + '"]}',
            '{"sql":"SELECT 1","progress":"' + LOOKUP + '"}',
            '{"progress":"Xem điểm của Nguyễn Văn Minh.",',
            '{"progress":"Kiểm tra ' + KEY + '",',
            '{"progress":"Đọc ' + QUERY['sql'] + '",',
        ):
            with self.subTest(fragment=fragment):
                self.assertIsNone(progress.intent(fragment))

    async def test_stream_waits_for_complete_first_field_and_announces_before_sql(self):
        events, snapshots, calls = [], [], []

        async def chunks(name, fragments):
            for i, text in enumerate(fragments):
                function = dict(arguments=text)
                if not i:
                    function['name'] = name
                delta = dict(reasoning_content=PRIVATE, tool_calls=[dict(index=0, function=function)])
                yield ('data: ' + json.dumps({'choices': [{'delta': delta}]}) + '\n\n').encode()
                snapshots.append([s['label'] for s in public_steps(events)])
            yield b'data: {"choices":[],"usage":{"prompt_tokens":20,"completion_tokens":7}}\n\ndata: [DONE]\n\n'

        def reply(request):
            calls.append(request)
            if len(calls) == 1:
                stream = chunks('query_data', ['{"progress":"' + LOOKUP[:12], LOOKUP[12:] + '",',
                                               json.dumps(QUERY)[1:]])
            else:
                stream = chunks('finish', [json.dumps(dict(progress=SUMMARY, **FINAL))])
            return httpx.Response(200, headers={'content-type': 'text/event-stream'}, content=stream)

        client = httpx.AsyncClient(transport=httpx.MockTransport(reply))
        with patch.object(httpx, 'AsyncClient', return_value=client):
            await self.run_provider('kingofapi', events)
        self.assertEqual(len(calls), 2)
        self.assertFalse(any(LOOKUP[:12] in label for label in snapshots[0]))
        self.assertIn(LOOKUP, snapshots[1])
        running = [(s['step_id'], s['label']) for s in public_steps(events) if s['status'] == 'running']
        self.assertEqual(running.count(('mcp_1', LOOKUP)), 1)
        self.assertNotIn(QUERY['sql'], str(public_steps(events)))


class ChatProgressTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.addCleanup(auth.invalidate_scope_cache)
        auth.invalidate_scope_cache()
        stack.enter_context(patch.dict('os.environ', MCP_SCHOOL_DEMO='1'))
        self.db = Source()
        self.db.granted = {1}
        for name in ('fetch_school_accounts', 'fetch_permissions', 'fetch_auth_org_summary',
                     'ensure_principal', 'authorization_version'):
            stack.enter_context(patch.object(engine, name, getattr(self.db, name)))
        stack.enter_context(patch.object(engine, 'log_audit'))
        stack.enter_context(patch.object(engine, 'execute_as_query_runner', return_value=dict(
            rows=[{'student_count': 53117}], columns=['student_count'], db_user='offline', engine_mode='offline')))
        stack.enter_context(patch.object(host, 'load_session_state', return_value=([], {})))
        stack.enter_context(patch.object(host, 'save_chat_turn'))
        stack.enter_context(patch.object(host.knowledge, 'bind_documents', return_value=None))
        stack.enter_context(patch.object(host, 'packet_store')).start_trace.return_value = 'offline'
        stack.enter_context(patch.dict(host._RESPONSE_CACHE, clear=True))
        self.remember = stack.enter_context(patch('backend.schema_chat.remember', return_value='offline'))
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://127.0.0.1:8000')
        self.addAsyncCleanup(self.client.aclose)

    async def stream(self, lookup=LOOKUP, summary=SUMMARY, *, revoke=False):
        query = QUERY if lookup is None else dict(progress=lookup, **QUERY)
        final = FINAL if summary is None else dict(progress=summary, **FINAL)
        replies = iter([completion('query_data', query), completion('finish', final)])

        async def respond(**kwargs):
            result = next(replies)
            if revoke and result.choices[0].message.tool_calls[0].function.name == 'finish':
                self.db.version = 'revoked'
                self.db.granted.clear()
            return result

        with patch('openai.AsyncOpenAI') as client:
            create = client.return_value.chat.completions.create = AsyncMock(side_effect=respond)
            body = dict(persona='user_1', session_id='offline', message='Đối chiếu điểm học kỳ',
                        llm_provider='openai', llm_api_key=KEY, debug_inspector=False)
            response = await self.client.post('/api/chat/stream', json=body)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(create.await_count, 2, response.text)
        self.assertNotIn('event: wire_log', response.text)
        self.assertNotIn(PRIVATE, response.text)
        self.assertNotIn(KEY, response.text)
        return [(kind.removeprefix('event: '), json.loads(data.removeprefix('data: ')))
                for kind, data in (block.split('\n') for block in response.text.strip().split('\n\n'))]

    async def test_distinct_public_labels_precede_verified_table_and_answer(self):
        events = await self.stream()
        steps = public_steps(events)
        labels = [(s['step_id'], s['label']) for s in steps]
        self.assertIn(('mcp_1', LOOKUP), labels)
        self.assertIn(('finish', SUMMARY), labels)
        self.assertLess(labels.index(('mcp_1', LOOKUP)), labels.index(('finish', SUMMARY)))
        self.assertEqual(len(set((s['step_id'], s['status']) for s in steps)), len(steps))
        self.assertEqual({label for step_id, label in labels if step_id != 'ingress'}, {LOOKUP, SUMMARY})
        self.assertNotIn(QUERY['sql'], str(steps))
        self.assertNotIn('53117', str(steps))
        tail = events[len(steps):]
        self.assertEqual([kind for kind, _ in tail], ['thinking_done', 'table_ready', 'answer_delta', 'done'])
        self.assertEqual(tail[1][1]['tables'][0]['rows'], [{'student_count': 53117}])
        self.assertEqual(tail[2][1]['delta'], ANSWER)
        self.assertEqual(tail[3][1]['answer'], ANSWER)

    async def test_missing_or_unsafe_progress_skips_only_the_affected_actions(self):
        for lookup, summary, expected in [
            (None, None, {}),
            ('   ', '', {}),
            ('Chạy ' + QUERY['sql'], 'Dùng ' + KEY, {}),
            ('Tra điểm của Nguyễn Văn Minh.', ['invalid progress'], {}),
            (None, SUMMARY, {'finish': SUMMARY}),
            (LOOKUP, {'label': SUMMARY}, {'mcp_1': LOOKUP}),
        ]:
            with self.subTest(lookup=lookup, summary=summary):
                host._RESPONSE_CACHE.clear()
                events = await self.stream(lookup, summary)
                steps = public_steps(events)
                self.assertTrue(any(s['step_id'] == 'ingress' and s['label'] for s in steps))
                self.assertEqual({(s['step_id'], s['label']) for s in steps if s['step_id'] != 'ingress'},
                                 set(expected.items()))
                self.assertNotIn(QUERY['explanation'], str(steps))
                self.assertNotIn('Nguyễn Văn Minh', str(steps))
                table = next(data for kind, data in events if kind == 'table_ready')
                self.assertEqual(table['tables'][0]['rows'], [{'student_count': 53117}])
                self.assertEqual(events[-2], ('answer_delta', {'delta': ANSWER}))
                self.assertEqual(events[-1][0], 'done')
                self.assertEqual(events[-1][1]['answer'], ANSWER)

    async def test_revocation_after_lookup_withholds_table_and_answer(self):
        events = await self.stream(revoke=True)
        self.assertTrue(public_steps(events))
        self.assertEqual(events[-1][0], 'error')
        self.assertFalse({'table_ready', 'answer_delta', 'done'} & {kind for kind, _ in events})
        self.assertNotIn('53117', str(events))
        self.assertNotIn(ANSWER, str(events))
        self.remember.assert_not_called()
