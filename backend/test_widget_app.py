"""The public chat app shows answers and nothing from the console behind it."""
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from backend import feedback, schema_chat, widget_app
from backend.chat_host import llm_agent
from backend.school_fixtures import fake_directory

URL = '/api/assistant/chat'
ASK = dict(session_id='s1', message='Lớp nào thấp nhất?')
RESULT = dict(answer='Lớp **10A2** thấp nhất.', session_id='s1', trace_id='tr_secret', llm_model='secret-model',
              usage={}, choices=['Học kỳ 1?'], steps=[dict(tool_name='query_data', arguments=dict(sql='SELECT secret'))],
              tables=[dict(columns=['classroom_id', 'classroom_name', 'dtb_ck', 'is_numeric', 'zz'], compiled_sql_clickhouse='secret',
                           rows=[dict(classroom_id=5, classroom_name='10A2', dtb_ck=6.125, is_numeric=1, zz=None)])])


class WidgetAppTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.seen = []
        directory = patch.object(widget_app, 'accounts', return_value=fake_directory(self))
        directory.start()
        self.addCleanup(directory.stop)

        async def answer(request, req, connection, persona, reader, model, school_chat, emit, activity):
            self.seen.append((persona.username, model, request.app, req.debug_inspector))
            if req.message == 'lỗi':
                raise RuntimeError('secret')
            if emit:
                await emit('wire_log', dict(summary='secret'))
                await activity('thinking_step', dict(step_id='ingress', status='running'))
                await activity('thinking_step', dict(step_id='mcp_1', label='SELECT secret', status='running', public=True))
                await activity('thinking_step', dict(step_id='mcp_1', label='Tính điểm trung bình.', status='running', public=True))
                await activity('thinking_step', dict(step_id='mcp_1', status='done', label='Tính điểm trung bình.', public=True))
            llm_agent.save_chat_turn('s1', persona.username, req.message, RESULT['answer'], 'tr_secret',
                                     dict(choices=RESULT['choices'], scope_fingerprint='f'), dict(scope_fingerprint='f'))
            return dict(RESULT)

        for change in (patch.object(llm_agent, 'CHAT_SQLITE_PATH', Path(folder.name) / 'chat.sqlite'),
                       patch.object(feedback, 'PATH', Path(folder.name) / 'feedback.sqlite'),
                       patch.object(widget_app, 'KEY_PATH', Path(folder.name) / 'account.key'),
                       patch.object(schema_chat, '_answer', answer),
                       patch.object(widget_app.console.engine, 'ensure_initialized'),
                       patch.multiple(widget_app.console.documents, start=AsyncMock(), stop=AsyncMock()),
                       patch.dict(os.environ, WIDGET_PERSONA='gv_thilan', WIDGET_API_KEY='')):
            change.start()
            self.addCleanup(change.stop)
        llm_agent._init_chat_db()
        self.web = TestClient(widget_app.app)

    def test_answer_history_and_nothing_else(self):
        text = self.web.post(URL, json=ASK).text
        self.assertEqual([x[7:] for x in text.splitlines() if x.startswith('event: ')],
                         ['start', 'status', 'step', 'status', 'step', 'step', 'delta', 'table', 'choices', 'done'])
        self.assertIn('"state": "done", "text": "Tính điểm trung bình."', text)
        self.assertIn('{"columns": ["Lớp", "ĐTB CK"], "rows": [["10A2", "6,12"]], "scores": [1]}', text)
        plain = self.web.post(URL, json=dict(ASK, stream=False)).json()
        self.assertEqual(plain['tables'][0]['rows'], [['10A2', '6,12']])
        history = self.web.post(URL, json=dict(session_id='s1', history=True)).json()
        self.assertEqual([(t['message'], t['answer'], len(t['tables']), t['choices']) for t in history['turns']],
                         [(ASK['message'], RESULT['answer'], 1, ['Học kỳ 1?'])] * 2)
        self.assertNotIn('secret', text + str(plain) + str(history))
        self.assertEqual({s[0] for s in self.seen}, {'gv_thilan'})
        self.assertTrue(all(s[2] is widget_app.console.app and s[3] is False for s in self.seen))

    def test_columns_have_vietnamese_names(self):
        for column, given, shown in (
                ('so_lop', None, 'Số lớp'), ('hs', None, 'Học sinh'), ('tong_hs', None, 'Tổng học sinh'),
                ('so_dong', 'So dong', 'Số dòng'), ('so_hoc_sinh', None, 'Số học sinh'),
                ('so_duoi_5', None, 'Số dưới 5'), ('diem_ck_tb', None, 'Điểm cuối kỳ trung bình'),
                ('tb_ck', 'Điểm TB cuối kỳ', 'Điểm TB cuối kỳ'), ('hs_nam', None, 'Hs nam'), ('school_name', None, 'Cơ sở')):
            self.assertEqual(widget_app._label(column, given), shown)

    def test_check_totals_are_not_shown_next_to_a_list(self):
        listed = dict(rows=[dict(lop='A', hs=1), dict(lop='B', hs=2)])
        totals = dict(rows=[dict(nam=2026, tong=3)])
        shown = lambda *tables: [len(t['rows']) for t in widget_app._public(dict(answer='x', tables=tables))['tables']]
        self.assertEqual(shown(listed, totals), [2])
        self.assertEqual(shown(totals, listed, listed), [2, 2])
        self.assertEqual(shown(totals), [1])

    def test_browser_cannot_choose_who_it_is(self):
        for extra in (dict(persona='gd_minhtri'), dict(llm_api_key='x'), dict(debug_inspector=True), dict(schema_id='x')):
            self.assertEqual(self.web.post(URL, json=dict(ASK, **extra)).status_code, 422)
        self.assertEqual(self.web.post(URL, json=ASK, headers={'Origin': 'https://other.example'}).status_code, 403)
        self.web.post(URL, json=ASK)
        with patch.dict(os.environ, WIDGET_PERSONA='gv_quochung'):
            self.assertEqual(self.web.post(URL, json=dict(session_id='s1', history=True)).status_code, 403)

    def test_page_files_are_served_and_packed(self):
        html = self.web.get('/').text
        packed = (widget_app.BASE_DIR / 'docker/Chat.Dockerfile.dockerignore').read_text().splitlines()
        for name in re.findall(r'/static/([^"]+)', html):
            self.assertEqual(self.web.get('/static/' + name).status_code, 200, name)
            self.assertIn('!web/' + name, packed)

    def test_reader_sees_and_deletes_only_their_own_chat(self):
        person = self.web.get('/api/assistant/me').json()
        self.assertEqual((person['context'], set(person)), ('gv_thilan', {'context', 'name', 'role', 'can_switch', 'usage'}))
        self.web.post(URL, json=ASK)
        with patch.dict(os.environ, WIDGET_PERSONA='gv_quochung'):
            self.assertEqual(self.web.delete(URL + '/s1').status_code, 403)
        self.assertEqual(self.web.delete(URL + '/s1', headers={'Origin': 'https://other.example'}).status_code, 403)
        self.assertEqual(len(self.web.post(URL, json=dict(session_id='s1', history=True)).json()['turns']), 1)
        self.assertEqual(self.web.delete(URL + '/s1').status_code, 200)
        self.assertEqual(self.web.post(URL, json=dict(session_id='s1', history=True)).json()['turns'], [])
        self.assertEqual(llm_agent.load_tables('s1'), {})

    def test_tables_survive_a_restart_and_stay_with_their_reader(self):
        self.web.post(URL, json=ASK)
        old = dict(session_id='s1', history=True)
        with TestClient(widget_app.app) as restarted:
            self.assertEqual(restarted.post(URL, json=old).json()['turns'][0]['tables'][0]['rows'], [['10A2', '6,12']])
            with patch.dict(os.environ, WIDGET_PERSONA='gv_quochung'):
                self.assertEqual(restarted.post(URL, json=old).status_code, 403)

    def test_switching_accounts_checks_permissions_and_cannot_be_forged(self):
        pick = lambda name, **k: self.web.post('/api/assistant/account', json=dict(username=name), **k)
        self.assertEqual([self.web.get('/api/assistant/accounts').status_code, pick('gv_quochung').status_code], [404, 404])
        grants = [SimpleNamespace(grant_level='CLASS', classroom_name=n, moving_group_name='', program_name='', school_name='')
                  for n in ('10A1', '10A1', '10A2', '11A1', '12A1')]
        with patch.dict(os.environ, WIDGET_SWITCH_ACCOUNTS='1'), \
             patch.object(widget_app, 'school_scope', return_value=SimpleNamespace(grants=grants)) as scope:
            listed = self.web.get('/api/assistant/accounts').json()
            self.assertEqual((listed['current'], set(listed['items'][0])), ('gv_thilan', {'context', 'name', 'role'}))
            self.web.post(URL, json=ASK)
            self.assertEqual(pick('gv_quochung', headers={'Origin': 'https://other.example'}).status_code, 403)
            self.assertEqual(pick('nobody').status_code, 404)
            scope.side_effect = widget_app.MiddlewareError('secret', 'S')
            refused = pick('gv_quochung')
            self.assertEqual((refused.status_code, 'secret' in refused.text), (403, False))
            self.assertEqual(self.web.get('/api/assistant/me').json()['context'], 'gv_thilan')
            scope.side_effect = None
            done = pick('gv_quochung')
            self.assertEqual(done.json()['reach'], '10A1, 10A2, 11A1 và 1 mục khác')
            self.assertIn('httponly', done.headers['set-cookie'].lower())
            self.assertEqual(self.web.get('/api/assistant/me').json()['context'], 'gv_quochung')
            self.assertEqual(self.web.post(URL, json=dict(session_id='s1', history=True)).status_code, 403)
            self.web.post(URL, json=dict(ASK, session_id='s2'))
            self.assertEqual(self.seen[-1][0], 'gv_quochung')
            forged = widget_app.jwt.encode(dict(sub='gd_minhtri', aud=widget_app.COOKIE, exp=9999999999), 'x' * 64, 'HS256')
            with TestClient(widget_app.app, cookies={widget_app._cookie(): forged}) as other:
                self.assertEqual(other.get('/api/assistant/me').status_code, 401)
                self.assertEqual(other.post(URL, json=ASK).status_code, 401)
        # With the demo setting off, an old cookie means nothing.
        self.assertEqual(self.web.get('/api/assistant/me').json()['context'], 'gv_thilan')

    def test_daily_questions_run_out_per_reader(self):
        left = lambda: self.web.get('/api/assistant/me').json()['usage']
        with patch.dict(os.environ, WIDGET_DAILY_QUESTIONS='2'):
            self.assertEqual(left(), dict(limit=2, left=2))
            self.web.post(URL, json=dict(ASK, message='lỗi'))  # A failure is free.
            self.assertIn('"usage": {"limit": 2, "left": 1}', self.web.post(URL, json=ASK).text)
            self.web.post(URL, json=dict(ASK, stream=False))
            self.web.delete(URL + '/s1')
            refused = self.web.post(URL, json=ASK)
            self.assertEqual((refused.status_code, left()['left']), (429, 0))
            self.assertIn('hết 2 lượt', refused.json()['detail'])
            self.assertEqual(self.web.post(URL, json=dict(session_id='s1', history=True)).status_code, 200)
            with patch.dict(os.environ, WIDGET_PERSONA='gv_quochung'):
                self.assertEqual(left()['left'], 2)
        with patch.dict(os.environ, WIDGET_DAILY_QUESTIONS='0'):
            self.assertIsNone(left())
            self.assertEqual(self.web.post(URL, json=ASK).status_code, 200)

    def test_console_is_not_published(self):
        for path in ('/api/bootstrap', '/api/persona/gd_minhtri/jwt', '/api/explorer/postgres/tables', '/api/packets',
                     '/mcp', '/docs', '/openapi.json', '/static/main.js', '/static/index.html', '/static/..%2f.env', '/widget/v1/..%2f.env'):
            self.assertEqual(self.web.get(path).status_code, 404, path)
        for path in ('/', '/nhung-thu', '/healthz', '/widget/v1/chat.js', '/static/chat-page.js',
                     '/static/fonts/be-vietnam-pro-latin-400-normal.woff2'):
            self.assertEqual(self.web.get(path).status_code, 200, path)

    def test_server_key_and_failures_stay_private(self):
        with patch.dict(os.environ, WIDGET_API_KEY='sk-server-key'):
            text = self.web.post(URL, json=ASK).text
            self.assertEqual(self.seen[-1][1]['api_key'], 'sk-server-key')
            self.assertNotIn('sk-server-key', text)
        text = self.web.post(URL, json=dict(ASK, message='lỗi')).text
        self.assertIn('event: error', text)
        self.assertNotIn('secret', text)
        self.assertEqual(self.web.post(URL, json=dict(ASK, message='lỗi', stream=False)).status_code, 502)

    def test_next_question_is_theirs_and_optional(self):
        url, body = '/api/assistant/next', dict(session_id='s1', picked=['a'])
        self.web.post(URL, json=ASK)
        self.assertEqual(self.web.post(url, json=body).json(), {'text': None})
        with patch.dict(os.environ, WIDGET_API_KEY='sk-server-key'), \
             patch.object(widget_app.next_prompt, 'guess', AsyncMock(return_value='lớp đó yếu môn nào')) as guess:
            self.assertEqual(self.web.post(url, json=body).json(), {'text': 'lớp đó yếu môn nào'})
            self.assertEqual(([m['content'] for m in guess.call_args[0][0]], guess.call_args[0][2]),
                             ([ASK['message'], RESULT['answer']], ['a']))
            self.assertEqual(self.web.post(url, json=body, headers={'Origin': 'https://other.example'}).status_code, 403)
            with patch.dict(os.environ, WIDGET_PERSONA='gv_quochung'):
                self.assertEqual(self.web.post(url, json=body).status_code, 403)
            self.assertEqual(guess.call_count, 1)

    def test_start_needs_an_active_role(self):
        for role in ('', 'unknown', 'gv_bikhoa'):
            with patch.dict(os.environ, WIDGET_PERSONA=role), self.assertRaises(RuntimeError), TestClient(widget_app.app):
                pass
        with TestClient(widget_app.app) as web:
            self.assertEqual(web.get('/healthz').status_code, 200)
