"""The suggested next message sounds like the reader, stays private and may be missing."""
import asyncio
import json
from functools import partial
from unittest import TestCase
from unittest.mock import patch

import httpx

from backend.chat_host import next_prompt

MODEL = dict(provider='kingofapi', model='m', api_key='sk-key', base_url='https://ai.example/v1')
ASKED = 't không cần biết cứ làm đi'
CHAT = [
    dict(role='user', content='Có bao nhiêu học sinh?', meta={}),
    dict(role='assistant', content='Có 137 học sinh.', meta=dict(names=['Trần Văn Bình'])),
    dict(role='user', content=ASKED, meta={}),
    dict(role='assistant', content='Nguyễn An yếu nhất. Bạn có muốn tôi làm tiếp không?',
         meta=dict(names=['Nguyễn An'], choices=['Có', 'Không'], has_table=True)),
]


class NextPromptTests(TestCase):
    def ask(self, reply, model=MODEL, chat=CHAT, picked=(), status=200):
        self.sent = []

        def answer(request):
            self.sent.append((request, json.loads(request.content)))
            data = (dict(content=[dict(type='text', text=reply)]) if model['provider'] == 'anthropic'
                    else dict(choices=[dict(message=dict(content=reply))]))
            return httpx.Response(status, json=data)

        with patch.object(next_prompt, 'complete', partial(next_prompt.complete, transport=httpx.MockTransport(answer))):
            return asyncio.run(next_prompt.guess(chat, model, picked))

    def test_model_gets_their_wording_without_names(self):
        self.assertEqual(self.ask('"t bảo làm luôn đi mà, xem TEN2 trước"'), 't bảo làm luôn đi mà, xem Nguyễn An trước')
        text = self.sent[0][1]['messages'][1]['content']
        self.assertNotIn('Nguyễn An', text)
        self.assertIn('TEN2 yếu nhất', text)
        self.assertIn('- Không', text)
        self.assertIn(f'- {ASKED}', text.split('<their_words>')[1])

    def test_accepted_suggestions_are_not_their_wording(self):
        self.ask('ừ', picked=['Có bao nhiêu học sinh?'])
        chat, words = self.sent[0][1]['messages'][1]['content'].split('<their_words>')
        self.assertIn('Có bao nhiêu', chat)
        self.assertNotIn('Có bao nhiêu', words)

    def test_each_provider(self):
        for provider, path in (('anthropic', '/v1/messages'), ('openai', '/v1/chat/completions'),
                               ('gemini', '/v1beta/openai/chat/completions')):
            self.assertEqual(self.ask('làm luôn đi', dict(MODEL, provider=provider)), 'làm luôn đi')
            self.assertEqual(self.sent[0][0].url.path, path)

    def test_no_suggestion_rather_than_a_bad_one(self):
        for reply in ('-', '', None, 'x' * 300, 'xem TEN9 đi', ASKED, 'khóa sk-key'):
            self.assertEqual(self.ask(reply), '', reply)
        self.assertEqual(self.ask('ừ', status=500), '')
        self.assertEqual((self.ask('ừ', chat=[]), self.sent), ('', []))
