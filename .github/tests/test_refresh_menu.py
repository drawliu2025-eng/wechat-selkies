"""Exercise the container's menu generator with a temporary filesystem and a fake Openbox."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from xml.etree import ElementTree as ET


ROOT = Path(__file__).resolve().parents[2] / "root"


class RefreshMenuTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.desktop = self.home / "Desktop"
        self.desktop.mkdir()
        self.menu = self.home / "config/.config/openbox/menu.xml"
        self.events = self.home / "events"
        openbox = self.home / "openbox"
        openbox.write_text('#!/bin/sh\necho "$*" >> "$HOME/events"\nexit 1\n')
        openbox.chmod(0o755)
        self.template = ROOT / "defaults/menu.xml"
        (self.home / "template.xml").write_bytes(self.template.read_bytes())
        self.script = (ROOT / "scripts/refresh-menu.sh").read_text()
        # Redirect container paths without inserting temporary directory names into shell code.
        for source, target in (
            ("/defaults/menu.xml", "./template.xml"),
            ("/config/", "./config/"),
            (" /usr/share/icons/", " ./icons/"),
        ):
            self.assertIn(source, self.script)
            self.script = self.script.replace(source, target)

    def run_script(self):
        env = dict(os.environ, HOME=str(self.home), PATH=str(self.home) + os.pathsep + os.environ["PATH"])
        return subprocess.run(["bash", "-c", self.script], cwd=self.home, env=env, capture_output=True, timeout=15)

    def refresh(self):
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, b"")
        return ET.parse(self.menu).getroot()[0]

    def test_empty_incomplete_and_unchanged_do_not_reconfigure_twice(self):
        self.refresh()
        self.assertEqual(self.menu.read_bytes(), self.template.read_bytes())
        before = self.menu.stat().st_mtime_ns
        for i, body in enumerate(["", "Name=only", "Exec=x", "Name=\nName=bad\nExec=x", "Exec=\nName=x\nExec=y"]):
            (self.desktop / f"{i}.desktop").write_text(body)
        self.refresh()
        self.assertEqual(self.menu.stat().st_mtime_ns, before)
        self.assertEqual(self.events.read_text(), "--reconfigure\n")

    def test_first_fields_reverse_order_escaping_and_unterminated_line(self):
        (self.desktop / "a file.desktop").write_text(
            'Name[en]=Ignored\nName=A & "B" <C>\nName=ignored\nExec=tool --x=a=b %F %u & <out>\nExec=ignored'
        )
        long_name = "Z" * 8192
        (self.desktop / "b.desktop").write_text(f"Exec=other %U %f\nIcon=/a&b\nName={long_name}")
        items = self.refresh()
        self.assertEqual(items[0].attrib, {"label": long_name, "icon": "/a&b"})
        self.assertEqual(items[0][0][0].text, "other")
        self.assertEqual(items[1].attrib, {"label": 'A & "B" <C>', "icon": "/usr/share/pixmaps/xterm-color_48x48.xpm"})
        self.assertEqual(items[1][0][0].text, "tool --x=a=b & <out>")
        self.assertEqual(items[2].get("label"), "WeChat")

    def test_backslashes_echo_flags_and_utf8_preserved(self):
        (self.desktop / "1-flags.desktop").write_text("Name=-n\nExec=-e\nIcon=-E\n")
        (self.desktop / "2-backslash.desktop").write_text(
            'Name=Foo\\nBar\\\nExec=wine C:\\Program Files\\app.exe %U \\\nIcon=/icons/a\\b"c&d.png\n'
        )
        (self.desktop / "3-utf8.desktop").write_text("Name=微信 测试\nExec=/usr/bin/app --tag=中文 %f\n", encoding="utf-8")
        items = self.refresh()
        self.assertEqual(items[0].attrib, {"label": "微信 测试", "icon": "/usr/share/pixmaps/xterm-color_48x48.xpm"})
        self.assertEqual(items[0][0][0].text, "/usr/bin/app --tag=中文")
        self.assertEqual(items[1].attrib, {"label": "Foo\\nBar\\", "icon": '/icons/a\\b"c&d.png'})
        self.assertEqual(items[1][0][0].text, "wine C:\\Program Files\\app.exe \\")
        self.assertEqual(items[2].attrib, {"label": "-n", "icon": "-E"})
        self.assertEqual(items[2][0][0].text, "-e")

    def test_failed_generation_keeps_the_previous_menu(self):
        entry = self.desktop / "a.desktop"
        entry.write_text("Name=Original\nExec=run\n")
        self.refresh()
        before = self.menu.read_bytes()
        entry.write_text("Name=New\nExec=run\n")

        for command in ("mv", "cmp"):
            with self.subTest(command=command):
                self.menu.write_bytes(before)
                self.events.write_text("--reconfigure\n")
                fake = self.home / command
                fake.write_text("#!/bin/sh\nexit 23\n")
                fake.chmod(0o755)
                try:
                    result = self.run_script()
                finally:
                    fake.unlink()
                self.assertEqual(result.returncode, 23)
                self.assertEqual(self.menu.read_bytes(), before)
                self.assertEqual(self.events.read_text(), "--reconfigure\n")
                self.assertEqual(list(self.menu.parent.glob("menu.xml.tmp.*")), [])

        with self.subTest(failure="missing_template"):
            template_copy = self.home / "template.xml"
            saved_template = template_copy.read_bytes()
            template_copy.unlink()
            try:
                result = self.run_script()
            finally:
                template_copy.write_bytes(saved_template)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(self.menu.read_bytes(), before)
            self.assertEqual(self.events.read_text(), "--reconfigure\n")

        with self.subTest(failure="directory_template"):
            template_copy = self.home / "template.xml"
            saved_template = template_copy.read_bytes()
            template_copy.unlink()
            template_copy.mkdir()
            try:
                result = self.run_script()
            finally:
                template_copy.rmdir()
                template_copy.write_bytes(saved_template)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(self.menu.read_bytes(), before)
            self.assertEqual(self.events.read_text(), "--reconfigure\n")

        with self.subTest(failure="truncated_stage_write"):
            # Writing a payload exceeding a small RLIMIT_FSIZE must fail before replacing menu.xml.
            import resource
            entry.write_text("Name=" + ("X" * 4096) + "\nExec=run\n")
            env = dict(os.environ, HOME=str(self.home), PATH=str(self.home) + os.pathsep + os.environ["PATH"])
            result = subprocess.run(
                ["bash", "-c", self.script],
                cwd=self.home,
                env=env,
                capture_output=True,
                timeout=15,
                preexec_fn=lambda: resource.setrlimit(resource.RLIMIT_FSIZE, (1024, 1024)),
            )
            entry.write_text("Name=New\nExec=run\n")
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(self.menu.read_bytes(), before)
            self.assertEqual(self.events.read_text(), "--reconfigure\n")
            self.assertEqual(list(self.menu.parent.glob("menu.xml.tmp.*")), [])

        if os.geteuid() != 0:
            with self.subTest(failure="unreadable_desktop"):
                entry.chmod(0o000)
                try:
                    result = self.run_script()
                finally:
                    entry.chmod(0o644)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.menu.read_bytes(), before)
                self.assertEqual(self.events.read_text(), "--reconfigure\n")

        with self.subTest(failure="directory_target"):
            self.menu.unlink()
            self.menu.mkdir()
            self.events.unlink()
            try:
                for _ in range(2):
                    result = self.run_script()
                    self.assertNotEqual(result.returncode, 0)
                    self.assertTrue(self.menu.is_dir())
                    self.assertEqual(list(self.menu.glob("menu.xml.tmp.*")), [])
                    self.assertEqual(list(self.menu.parent.glob("menu.xml.tmp.*")), [])
                    self.assertFalse(self.events.exists())
            finally:
                self.menu.rmdir()
                self.menu.write_bytes(before)

        with self.subTest(feature="tab_and_cr_attribute_escaping"):
            (self.desktop / "tabcr.desktop").write_text(
                "Name=Line\tTab\rCarriage\nExec=run\nIcon=/opt/a\tb\rc.png\n"
            )
            items = self.refresh()
            self.assertEqual(items[0].get("label"), "Line\tTab\rCarriage")
            self.assertEqual(items[0].get("icon"), "/opt/a\tb\rc.png")
            (self.desktop / "tabcr.desktop").unlink()

    def test_icon_priority_and_unresolved_names(self):
        (self.desktop / "a.desktop").write_text("Name=App\nExec=run\nIcon=app\nIcon=ignored\n")
        icons = []
        for base, size in [("config/proot-apps/z/usr/share/icons", "256x256"),
                           ("config/proot-apps/a/usr/share/icons", "512x512"), ("icons", "128x128")]:
            path = self.home / base / "hicolor" / size / "apps/app.png"
            path.parent.mkdir(parents=True)
            path.touch()
            icons.append(path)
        for path in icons:
            self.assertEqual(self.refresh()[0].get("icon"), "./" + str(path.relative_to(self.home)))
            path.unlink()
        self.assertEqual(self.refresh()[0].get("icon"), "app")
        self.assertEqual(len(self.events.read_text().splitlines()), 4)

    def test_no_external_grep_sed_or_find_subprocesses_invoked(self):
        for command in ("grep", "sed", "find", "ls"):
            trap = self.home / command
            trap.write_text("#!/bin/sh\necho unexpected subprocess: " + command + " >&2\nexit 99\n")
            trap.chmod(0o755)
        icon_path = self.home / "config/proot-apps/p/usr/share/icons/hicolor/256x256/apps/demo.png"
        icon_path.parent.mkdir(parents=True)
        icon_path.touch()
        (self.desktop / "demo.desktop").write_text('Name=Demo & "App"\nExec=demo %F %u\nIcon=demo\n')
        items = self.refresh()
        self.assertEqual(items[0].attrib, {"label": 'Demo & "App"', "icon": "./" + str(icon_path.relative_to(self.home))})
        self.assertEqual(items[0][0][0].text, "demo")

    def test_missing_desktop_dir_and_broken_symlink_icon_handled(self):
        shutil.rmtree(self.desktop)
        self.refresh()
        self.assertEqual(self.menu.read_bytes(), self.template.read_bytes())

        self.desktop.mkdir()
        (self.desktop / "dir.desktop").mkdir()
        dangling = self.home / "config/proot-apps/p/usr/share/icons/hicolor/256x256/apps/dangling.png"
        dangling.parent.mkdir(parents=True)
        dangling.symlink_to("/nonexistent/icon.png")
        (self.desktop / "app.desktop").write_text("Name=LinkApp\nExec=run\nIcon=dangling\n")
        items = self.refresh()
        self.assertEqual(items[0].attrib, {"label": "LinkApp", "icon": "./" + str(dangling.relative_to(self.home))})
        self.assertEqual(items[1].get("label"), "WeChat")


if __name__ == "__main__":
    unittest.main()
