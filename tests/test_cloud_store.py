"""只测试 HTTP 边界，不连接真实项目。"""

import os
import unittest
from unittest.mock import Mock, patch

import requests

from backend import cloud_store


URL = "https://example.supabase.co"
SECRET = "sb_secret_offline-test"
KEY = "assets/" + "b" * 64 + ".webp"
WEBP = b"RIFF0000WEBPtest"


def reply(body=None, code=200, content=b""):
    res = Mock(status_code=code, content=content)
    res.json.return_value = body
    return res


class CloudTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(
            os.environ,
            {
                "ENVFIGURE_SUPABASE_URL": URL + "/",
                "ENVFIGURE_SUPABASE_KEY": SECRET,
            },
        )
        env.start()
        self.addCleanup(env.stop)
        http = patch.object(requests, "request")
        self.http = http.start()
        self.addCleanup(http.stop)
        self.store = cloud_store.connect()

    def test_optional_and_fail_closed(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(cloud_store.connect())
            os.environ["ENVFIGURE_SUPABASE_URL"] = URL
            with self.assertRaises(cloud_store.CloudError):
                cloud_store.connect()
        for bad in [URL + ".example", URL + "/path", "http://example.supabase.co"]:
            with patch.dict(os.environ, ENVFIGURE_SUPABASE_URL=bad):
                with self.assertRaises(cloud_store.CloudError):
                    cloud_store.connect()
        with patch.dict(os.environ, ENVFIGURE_SUPABASE_KEY="sb_publishable_123"):
            with self.assertRaises(cloud_store.CloudError):
                cloud_store.connect()
        self.http.assert_not_called()

    def test_first_insert_and_update(self):
        self.http.side_effect = [
            reply([]),
            reply([{"version": 1}], 201),
            reply([{"version": 1, "data": {"n": 3}}]),
            reply([{"version": 2}]),
        ]
        self.assertEqual(self.store.load(), (0, {}))
        self.assertEqual(self.store.save(0, {"n": 3}), 1)
        self.assertEqual(self.store.load(), (1, {"n": 3}))
        self.assertEqual(self.store.save(1, {"n": 4}), 2)
        _, first, _, last = self.http.call_args_list
        self.assertEqual(first.args, ("POST", URL + "/rest/v1/envfigure_catalog"))
        self.assertEqual(first.kwargs["json"], {"id": 1, "version": 1, "data": {"n": 3}})
        self.assertEqual(last.args[0], "PATCH")
        self.assertEqual(
            last.kwargs["params"], {"id": "eq.1", "version": "eq.1", "select": "version"}
        )
        self.assertEqual(last.kwargs["headers"]["Prefer"], "return=representation")
        for call in self.http.call_args_list:
            self.assertEqual(call.kwargs["headers"]["apikey"], SECRET)
            self.assertNotIn("Authorization", call.kwargs["headers"])
            self.assertFalse(call.kwargs["allow_redirects"])

    def test_conflict_does_not_overwrite(self):
        self.http.side_effect = [reply(code=409), reply([])]
        with self.assertRaises(cloud_store.Conflict):
            self.store.save(0, {})
        with self.assertRaises(cloud_store.Conflict):
            self.store.save(1, {})
        self.assertEqual(self.http.call_count, 2)

    def test_private_webp_only(self):
        for key in ["../file", KEY + "/x", "thumbs/../" + KEY, "http://test"]:
            with self.assertRaises(cloud_store.CloudError):
                self.store.get(key)
        with self.assertRaises(cloud_store.CloudError):
            self.store.put(KEY, b"unrecognized")
        self.http.assert_not_called()
        self.http.return_value = reply({"public": True})
        with self.assertRaises(cloud_store.CloudError):
            self.store.put(KEY, WEBP)
        self.assertEqual(self.http.call_count, 1)
        self.http.side_effect = [reply({"public": False}), reply(), reply(content=WEBP)]
        self.store.put(KEY, WEBP)
        self.assertEqual(self.store.get(KEY), WEBP)
        post, get = self.http.call_args_list[-2:]
        self.assertEqual(post.kwargs["headers"]["x-upsert"], "false")
        self.assertEqual(post.kwargs["data"], WEBP)
        self.assertIn("/authenticated/envfigure-private/", get.args[1])

    def test_retry_same_image_only(self):
        self.http.side_effect = [
            reply({"public": False}),
            reply(code=409),
            reply(content=WEBP),
            reply({"public": False}),
            reply(code=400),
            reply(content=WEBP + b"new"),
        ]
        self.store.put(KEY, WEBP)
        with self.assertRaises(cloud_store.Conflict):
            self.store.put(KEY, WEBP)

    def test_unexpected_responses_and_no_secrets(self):
        self.http.side_effect = [
            requests.Timeout(SECRET),
            reply(code=302),
            reply(code=401),
            reply({"secret": SECRET}),
            reply([{"version": 5, "data": None}]),
        ]
        for _ in range(5):
            with self.assertRaises(cloud_store.CloudError) as err:
                self.store.load()
            self.assertNotIn(SECRET, str(err.exception))


if __name__ == "__main__":
    unittest.main()
