"""Exercise the container's menu generator with a temporary filesystem and a fake Openbox."""
import os
from pathlib import Path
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
            ("/tmp/menu.xml", "./temporary.xml"),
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

    def test_failed_generation_keeps_the_previous_menu(self):
        entry = self.desktop / "a.desktop"
        entry.write_text("Name=Original\nExec=run\n")
        self.refresh()
        before = self.menu.read_bytes()
        entry.write_text("Name=New\nExec=run\n")
        for command in ("grep", "sed", "cp", "cmp"):
            with self.subTest(command=command):
                fake = self.home / command
                fake.write_text("#!/bin/sh\nexit 23\n")
                fake.chmod(0o755)
                result = self.run_script()
                fake.unlink()
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.menu.read_bytes(), before)
                self.assertEqual(self.events.read_text(), "--reconfigure\n")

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
