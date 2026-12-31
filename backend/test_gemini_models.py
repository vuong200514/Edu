import asyncio
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from google.genai import errors

from backend.chat_host import gemini_models as models

MINUTE = {'error': {'details': [{'violations': [{'quotaId': 'GenerateRequestsPerMinutePerProjectPerModel'}]}, {'retryDelay': '37s'}]}}
DAY = {'error': {'details': [{'violations': [{'quotaId': 'GenerateRequestsPerDayPerProjectPerModel'}]}, {'retryDelay': '5s'}]}}


class Client:
    """Each model answers, or fails with what its queue holds."""

    def __init__(self, **failures):
        self.failures, self.asked, self.silent, self.stopped = failures, [], (), []
        self.aio = self.models = self

    async def generate_content(self, *, model, contents):
        self.asked.append(model)
        if model in self.silent:
            try:
                await asyncio.Event().wait()
            finally:
                self.stopped.append(model)
        queue = self.failures.get(model, [])
        if queue:
            raise queue.pop(0)
        return f'{model}:{contents}'


def error(code, body=None):
    return errors.APIError(code, body or {})


class GeminiModelsTest(unittest.TestCase):
    def setUp(self):
        models._resting.clear(), models._failures.clear()
        self.now = 1000.0
        self.sleep = AsyncMock(side_effect=self.pass_time)
        for item in (patch.object(models, 'LLM_FALLBACK_MODELS', ('b', 'c')), patch.object(models.asyncio, 'sleep', self.sleep),
                     patch.object(models.time, 'monotonic', lambda: self.now), patch.object(models.log, 'warning')):
            item.start()
            self.addCleanup(item.stop)

    def pass_time(self, seconds):
        self.now += seconds

    def ask(self, client, key='key'):
        return asyncio.run(models.generate(client, key, 'a', contents='hi'))

    def test_out_of_quota_moves_on_and_comes_back(self):
        client = Client(a=[error(429, MINUTE)])
        self.assertEqual((self.ask(client), self.ask(client)), ('b:hi', 'b:hi'))
        self.assertEqual(client.asked, ['a', 'b', 'b'])   # Not asked again while it rests.
        self.now += 39
        self.assertEqual(self.ask(client), 'a:hi')
        self.assertEqual(self.sleep.call_args_list[0].args[0], 0)

    def test_daily_quota_rests_longer(self):
        client = Client(a=[error(429, DAY)])
        self.ask(client)
        self.now += 600
        self.assertEqual(self.ask(client), 'b:hi')

    def test_busy_retired_and_silent_models_are_skipped(self):
        for failure in (error(503), error(404), httpx.ReadTimeout('slow')):
            models._resting.clear()
            self.assertEqual(self.ask(Client(a=[failure], b=[error(503)])), 'c:hi')

    def test_waits_when_every_model_is_busy(self):
        self.assertEqual(self.ask(Client(a=[error(503)], b=[error(503)], c=[error(503)])), 'a:hi')

    def test_gives_up_when_all_are_out(self):
        client = Client(**{name: [error(429, DAY)] * 9 for name in 'abc'})
        with self.assertRaises(errors.APIError):
            self.ask(client)
        self.assertEqual(client.asked, ['a', 'b', 'c'])

    def test_a_bad_request_or_key_is_not_retried(self):
        for code in (400, 403):
            client = Client(a=[error(code)])
            with self.assertRaises(errors.APIError):
                self.ask(client)
            self.assertEqual(client.asked, ['a'])

    def test_keys_do_not_share_a_rest(self):
        client = Client(a=[error(429, MINUTE)])
        self.ask(client)
        self.assertEqual(self.ask(client, 'other'), 'a:hi')

    def test_suggestions_spare_the_main_model(self):
        self.assertEqual((models.order('a'), models.order('b'), models.order('a', spare=True)), (['a', 'b', 'c'], ['b', 'c'], ['b', 'c', 'a']))


class SilentModelTest(unittest.TestCase):
    def test_another_model_answers_and_goes_first_next_time(self):
        models._resting.clear(), models._failures.clear()
        client = Client()
        client.silent = ('a', 'b')
        with patch.object(models, 'LLM_FALLBACK_MODELS', ('b', 'c')), patch.object(models, 'SLOW', 0.02), patch.object(models.log, 'warning'):
            for asked in (['a', 'b', 'c'], ['c']):
                client.asked = []
                self.assertEqual(asyncio.run(models.generate(client, 'key', 'a', contents='hi')), 'c:hi')
                self.assertEqual(client.asked, asked)
        self.assertEqual(sorted(client.stopped), ['a', 'b'])   # Not left running.


if __name__ == '__main__':
    unittest.main()
