import json
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import Mock, patch

import report_watch as watch
import storage
import tools


class ReportWatchTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.directory = self.root / "out/.report-watch"
        self.stack.enter_context(patch.object(watch, "ROOT", self.root))
        self.stack.enter_context(patch.object(watch, "DIRECTORY", self.directory))
        self.config = {"server": "https://ntfy.sh", "topic": "test-topic",
                       "project": "Kakapo", "folder_id": ""}

    def service(self, *pages):
        service = Mock()
        service.files.return_value.list.return_value.execute.side_effect = pages
        return service

    def report(self, identity="one", version="1", name="Kakapo — аудит безопасности"):
        return {"id": identity, "name": name, "modifiedTime": "2026-12-25T10:00:00Z",
                "version": version}

    def check(self, files, notify):
        return watch.check_once(self.config, service=self.service({"files": files}), notify=notify)

    def test_baseline_then_only_new_or_changed_reports_notify(self):
        notify = Mock()
        first = self.report()
        self.assertEqual(self.check([first], notify), (0, 0))
        notify.assert_not_called()
        self.assertEqual(self.check([first], notify), (0, 0))
        notify.assert_not_called()
        new = self.report("two")
        self.assertEqual(self.check([first, new], notify), (1, 0))
        notify.assert_called_once()
        notify.reset_mock()
        self.assertEqual(self.check([self.report(version="2"), new], notify), (0, 1))
        notify.assert_called_once()
        self.assertNotIn(first["name"], notify.call_args.args[2])
        notify.reset_mock()
        self.assertEqual(self.check([self.report(version="2"), new], notify), (0, 0))
        notify.assert_not_called()
        self.assertEqual((self.directory / "state.json").stat().st_mode & 0o777, 0o600)

    def test_delivery_failure_keeps_state_for_retry(self):
        self.check([self.report()], Mock())
        before = (self.directory / "state.json").read_bytes()
        failing = Mock(side_effect=OSError("network"))
        with self.assertRaises(OSError):
            self.check([self.report(version="2")], failing)
        self.assertEqual((self.directory / "state.json").read_bytes(), before)
        delivered = Mock()
        self.assertEqual(self.check([self.report(version="2")], delivered), (0, 1))
        delivered.assert_called_once()

    def test_all_pages_and_russian_project_name(self):
        service = self.service(
            {"files": [self.report()], "nextPageToken": "second"},
            {"files": [self.report("two", name="Какапо: новый отчёт"),
                       self.report("other", name="Other project audit"),
                       self.report("notes", name="Kakapo notes")]},
        )
        result = watch.list_reports(service, self.config)
        self.assertEqual(set(result), {"one", "two"})
        self.assertEqual(service.files.return_value.list.call_args.kwargs["pageToken"], "second")
        fields = service.files.return_value.list.call_args.kwargs["fields"]
        self.assertNotIn("fullText", fields)

    def test_partial_search_and_repeated_pages_cannot_overwrite_state(self):
        self.check([self.report()], Mock())
        original = (self.directory / "state.json").read_bytes()
        for service in (
            self.service({"files": [], "incompleteSearch": True}),
            self.service({"files": [], "nextPageToken": "same"},
                         {"files": [], "nextPageToken": "same"}),
        ):
            with self.assertRaises(RuntimeError):
                watch.check_once(self.config, service=service, notify=Mock())
            self.assertEqual((self.directory / "state.json").read_bytes(), original)

    def test_disappearing_document_does_not_notify_again_when_it_returns(self):
        notify = Mock()
        self.check([self.report()], notify)
        self.check([], notify)
        self.check([self.report()], notify)
        notify.assert_not_called()

    def test_corrupt_state_is_not_reset_silently(self):
        storage.atomic_write_json(self.directory / "state.json", [], root=self.root)
        with self.assertRaises(ValueError):
            self.check([self.report()], Mock())
        self.assertEqual(watch.load_json(self.directory / "state.json"), [])

    def test_changed_search_criteria_establish_new_baseline(self):
        self.check([self.report()], Mock())
        self.config["folder_id"] = "different-folder"
        notify = Mock()
        self.check([self.report("new")], notify)
        notify.assert_not_called()

    def test_private_directory_and_lock(self):
        with watch.watcher_lock():
            self.assertEqual(self.directory.stat().st_mode & 0o777, 0o700)
            with self.assertRaises(RuntimeError):
                with watch.watcher_lock():
                    self.fail("second watcher acquired the lock")
        with watch.watcher_lock():
            pass
        self.assertTrue(tools.protected_name(self.directory / "config.json"))

    def test_config_validation(self):
        for change in ({"server": "http://remote.invalid"}, {"topic": "bad/topic"},
                       {"folder_id": "x' or trashed = true"}, {"project": ""}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                watch.validate_config({**self.config, **change})

    def test_ntfy_sends_only_generic_message_and_requires_acknowledgement(self):
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = b'{"event":"message","id":"accepted"}'
        opener = Mock()
        opener.open.return_value = response
        with patch.object(watch, "build_opener", return_value=opener):
            watch.send_notification(self.config, "Kakapo", "Новый отчёт")
            request = opener.open.call_args.args[0]
            payload = json.loads(request.data)
            self.assertEqual(payload["topic"], "test-topic")
            self.assertEqual(payload["message"], "Новый отчёт")
            self.assertEqual(set(payload), {"topic", "title", "message", "priority"})
            response.read.return_value = b'{"event":"open"}'
            with self.assertRaises(RuntimeError):
                watch.send_notification(self.config, "Kakapo", "test")

    def test_setup_and_missing_login(self):
        self.assertEqual(watch.main(["--setup", "--topic", "test-topic"]), 0)
        self.assertEqual(watch.load_json(self.directory / "config.json")["topic"], "test-topic")
        with self.assertRaisesRegex(RuntimeError, "--login"):
            watch.credentials()
        with patch.object(watch.sys.stdin, "isatty", return_value=False):
            with self.assertRaisesRegex(RuntimeError, "терминале"):
                watch.credentials(login=True)
