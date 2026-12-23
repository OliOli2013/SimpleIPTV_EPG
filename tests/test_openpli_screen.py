"""Simulate Enigma2 instantiating the actual dialogs before creating native labels."""
import ast
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock


class Screen(dict):
    def __init__(self, session):
        self.onLayoutFinish = []
        self.onClose = []
        self.close = Mock()

    def layout(self):
        for widget in self.values():
            if isinstance(widget, ScrollLabel):
                widget.long_text = Mock()
        for callback in self.onLayoutFinish:
            callback()


class ScrollLabel:
    def __init__(self, value):
        self.long_text = None
        self.text = value

    def setText(self, text):
        self.text = text

    def lastPage(self):
        # OpenPLi 10.0 ScrollLabel.setPos uses long_text.move unconditionally.
        self.long_text.move(0)

    pageUp = pageDown = lastPage


class ConfigListScreen:
    def __init__(self, *args, **kwargs):
        self['config'] = Mock()


def dialogs(running=False):
    worker = SimpleNamespace(running=running, task_name='EPG', last_progress='25%',
                             progress_snapshot=lambda: dict(seq=1, running=running, lines=['25%'] if running else []))
    env = dict(Screen=Screen, ConfigListScreen=ConfigListScreen, ScrollLabel=ScrollLabel,
               _main_skin=Mock(), _simple_skin=Mock(), set_active_session=Mock(),
               _footer_text=Mock(), Label=lambda text: Mock(), Pixmap=Mock, ActionMap=Mock(), eTimer=Mock,
               GLOBAL_WORKER=worker, PLUGIN_TITLE='EPG', PLUGIN_VERSION='test', PLUGIN_BUILD='r1',
               getConfigListEntry=Mock(), cfg=Mock(), load_state=lambda: {}, _fmt_time=lambda x: '-',
               LOG_FILE='fixture', io_open=Mock(side_effect=OSError()))
    for name in ['T', 'T_log', 'to_text', 'tr']:
        env[name] = str
    path = Path(__file__).resolve().parents[1] / 'src' / 'screens.py'
    module = ast.parse(path.read_text())
    module.body = [node for node in module.body if isinstance(node, ast.ClassDef)
                   and node.name in ('SimpleIPTVEPGMain', 'LogScreen')]
    exec(compile(module, str(path), 'exec'), env)
    return env


class OpenPLiStartup(unittest.TestCase):
    def test_idle_advanced_and_running_import(self):
        for advanced, running in [(False, False), (True, False), (False, True)]:
            with self.subTest(advanced=advanced, running=running):
                dialog = dialogs(running)['SimpleIPTVEPGMain'](None, advanced)
                self.assertIsNone(dialog['status'].long_text)
                dialog._live_timer.start.assert_not_called()
                dialog.layout()
                self.assertIn('25%' if running else 'ready', dialog['status'].text)
                self.assertTrue(dialog['status'].long_text.move.called)
                dialog._live_timer.start.assert_called_once()
                dialog._on_close()
                dialog['status'].long_text = None
                dialog._append('late callback')
                dialog._poll_worker()
                dialog._live_timer.stop.assert_called_once()

    def test_callback_after_openpli_destroys_screen(self):
        # Screen.doClose() runs all close callbacks, removes widgets,
        # then clears __dict__. A background import may finish later.
        from unittest.mock import patch
        import sys
        env = dialogs(True)
        env['MessageBox'] = Mock()
        env['cfg'].notify_done.value = True
        dialog = env['SimpleIPTVEPGMain'](None)
        dialog.layout()
        for callback in dialog.onClose:
            callback()
        dialog.clear()
        dialog.__dict__.clear()
        dialog._append('late result')
        dialog._poll_worker()
        for method in ('_done_picons','_done_probe','_done_mapping','_done_version','_done_update'):
            getattr(dialog, method)(True, {}, False)
        notify = Mock()
        with patch.dict(sys.modules, {'Tools':Mock(), 'Tools.Notifications':notify}):
            dialog._done_import(True, {}, False)
            notify.AddNotification.assert_called_once()
            env['cfg'].notify_done.value = False
            dialog._done_import(False, {}, False)
            notify.AddNotification.assert_called_once()

    def test_log_window(self):
        dialog = dialogs()['LogScreen'](None)
        self.assertIsNone(dialog['content'].long_text)
        dialog.layout()
        dialog['content'].long_text.move.assert_called_once()
        dialog.refresh()
        self.assertEqual(dialog['content'].long_text.move.call_count, 2)
