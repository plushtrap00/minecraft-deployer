"""
Archivos de config de un modpack (services/modpacks/config_files.py y las
rutas del editor): qué carpetas y etiquetas salen en el árbol, y que guardar
deje copia para deshacer, avise si el archivo cambió mientras se editaba y no
escriba un archivo roto.
"""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from routes.modpacks import mod_files
from services.app import utils
from services.modpacks import config_files, modpack


class ConfigFilesTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.pack = self.root / "pack"
        config = self.pack / "config"
        (config / "sub").mkdir(parents=True)
        (self.pack / "mundo" / "serverconfig").mkdir(parents=True)
        (self.pack / "defaultconfigs").mkdir()
        (self.pack / "server.properties").write_text("level-name=mundo\n", encoding="utf-8", newline="\n")
        (config / "mod-server.toml").write_text("[a]\n#Range: 0 ~ 10\nx = 1\n", encoding="utf-8", newline="\n")
        (config / "mod-client.toml").write_text("y = true\n", encoding="utf-8", newline="\n")
        (config / "ftb.snbt").write_text("{\n\tz: 1\n}\n", encoding="utf-8", newline="\n")
        (config / "moved.snbt").write_text("{ w: 1 }\n", encoding="utf-8", newline="\n")
        (config / "sub" / "notes.txt").write_text("la búsqueda encuentra esto\n", encoding="utf-8", newline="\n")
        (config / "old.bak").write_text("no sale", encoding="utf-8", newline="\n")
        server = self.pack / "mundo" / "serverconfig"
        server.joinpath("ftb.snbt").write_text("{\n\tz: 5\n}\n", encoding="utf-8", newline="\n")
        server.joinpath("moved.snbt").write_text("# File has moved!\n# Edit config/moved.snbt\n", encoding="utf-8", newline="\n")
        (self.pack / "defaultconfigs" / "mod-server.toml").write_text("[a]\nx = 3\n", encoding="utf-8", newline="\n")
        for module in (config_files, utils, modpack):
            patcher = mock.patch.object(module, "DEFAULT_SERVERS_PATH", self.root)
            patcher.start()
            self.addCleanup(patcher.stop)
        utils._configs_cache.clear()
        config_files._extra_cache.clear()
        patcher = mock.patch("services.server.server_control.running_modpack", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.request = SimpleNamespace(state=SimpleNamespace())

    def body(self, response):
        return json.loads(response.body)

    def test_tree_roots_and_tags(self):
        tree = config_files.config_tree("pack")
        files = [f for group in tree["mods"].values() for f in group]
        self.assertIn("sub/notes.txt", files)
        self.assertIn("ftb.snbt", files)
        self.assertNotIn("old.bak", files)
        self.assertEqual(tree["roots"]["serverconfig"]["label"], "mundo/serverconfig")
        self.assertEqual(tree["roots"]["defaultconfigs"]["files"], ["mod-server.toml"])
        self.assertEqual(tree["tags"]["config:mod-client.toml"], ["client"])
        self.assertEqual(tree["tags"]["config:ftb.snbt"], ["overridden"])
        # La copia del mundo que solo dice «se ha movido» no anula la de config/.
        self.assertNotIn("config:moved.snbt", tree["tags"])
        self.assertEqual(tree["tags"]["serverconfig:moved.snbt"], ["stub"])

    def test_open_file_with_notes_and_form(self):
        data = self.body(mod_files.get_config_file("pack", "ftb.snbt"))
        self.assertEqual(data["notes"], [{"kind": "overridden", "path": "mundo/serverconfig/ftb.snbt"}])
        self.assertEqual(data["form"]["format"], "snbt")
        self.assertFalse(data["has_backup"])
        data = self.body(mod_files.get_config_file("pack", "ftb.snbt", root="serverconfig"))
        self.assertEqual(data["content"], "{\n\tz: 5\n}\n")
        self.assertEqual(self.body(mod_files.get_config_file("pack", "mod-client.toml"))["notes"], [{"kind": "client"}])

    def save(self, **kwargs):
        args = dict(content=None, root="config", changes=None, mtime="", force=False)
        args.update(kwargs)
        path = args.pop("path", "mod-server.toml")
        return mod_files.save_config_file(self.request, "pack", path, **args)

    def test_save_changes_backup_and_undo(self):
        target = self.pack / "config" / "mod-server.toml"
        opened = self.body(mod_files.get_config_file("pack", "mod-server.toml"))
        field = opened["form"]["sections"][0]["fields"][0]
        response = self.save(changes=json.dumps({field["id"]: "7"}), mtime=opened["mtime"])
        self.assertEqual(response.status_code, 200)
        saved = self.body(response)
        self.assertEqual(target.read_text(encoding="utf-8"), "[a]\n#Range: 0 ~ 10\nx = 7\n")
        self.assertTrue(saved["has_backup"])
        self.assertEqual(self.request.state.activity_detail, "config/mod-server.toml")
        # Deshacer vuelve a lo de antes, y deshacer otra vez, a lo guardado.
        mod_files.undo_config_file(self.request, "pack", "mod-server.toml")
        self.assertIn("x = 1", target.read_text(encoding="utf-8"))
        mod_files.undo_config_file(self.request, "pack", "mod-server.toml")
        self.assertIn("x = 7", target.read_text(encoding="utf-8"))
        # La copia no se guarda dentro del modpack.
        self.assertFalse(any("file-history" in str(p) for p in self.pack.rglob("*")))

    def test_out_of_range_and_broken_text_are_refused(self):
        target = self.pack / "config" / "mod-server.toml"
        before = target.read_text(encoding="utf-8", newline="\n")
        field = self.body(mod_files.get_config_file("pack", "mod-server.toml"))["form"]["sections"][0]["fields"][0]
        response = self.save(changes=json.dumps({field["id"]: "11"}))
        self.assertEqual(response.status_code, 400)
        self.assertIn("entre 0 y 10", self.body(response)["field_errors"][0]["message"])
        response = self.save(content="[a]\nx = \n")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.body(response)["line"], 2)
        self.assertEqual(target.read_text(encoding="utf-8"), before)

    def test_conflict_when_changed_on_disk(self):
        target = self.pack / "config" / "mod-server.toml"
        opened = self.body(mod_files.get_config_file("pack", "mod-server.toml"))
        target.write_text("[a]\nx = 2\n", encoding="utf-8", newline="\n")
        import os
        os.utime(target, ns=(1, 1))
        response = self.save(content="[a]\nx = 3\n", mtime=opened["mtime"])
        self.assertEqual(response.status_code, 409)
        self.assertIn("x = 2", target.read_text(encoding="utf-8"))
        response = self.save(content="[a]\nx = 3\n", mtime=opened["mtime"], force=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn("x = 3", target.read_text(encoding="utf-8"))

    def test_search_inside_files(self):
        found = config_files.search_configs("pack", "BÚSQUEDA")
        self.assertEqual(found["matches"], [{"root": "config", "path": "sub/notes.txt", "line": 1,
                                             "text": "la búsqueda encuentra esto"}])
        roots = {m["root"] for m in config_files.search_configs("pack", "x =")["matches"]}
        self.assertEqual(roots, {"config", "defaultconfigs"})

    def test_unknown_root_is_refused(self):
        from fastapi import HTTPException
        with self.assertRaises(HTTPException) as ctx:
            mod_files.get_config_file("pack", "x.toml", root="../..")
        self.assertEqual(ctx.exception.status_code, 400)

    def test_format_endpoints(self):
        doc = self.body(mod_files.parse_config_text("a.toml", "b = 1\n"))
        field_id = doc["sections"][0]["fields"][0]["id"]
        applied = self.body(mod_files.apply_config_changes("a.toml", "b = 1\n", json.dumps({field_id: "2"})))
        self.assertEqual(applied["content"], "b = 2\n")
        response = mod_files.apply_config_changes("a.toml", "b = 1\n", json.dumps({field_id: "x"}))
        self.assertEqual(response.status_code, 400)


if __name__ == "__main__":
    unittest.main()
