"""
Formulario de los archivos de config (services/modpacks/config_formats.py):
que se lean bien los campos de cada formato y que guardar desde el formulario
cambie solo el valor tocado, sin estropear nada más del archivo.

Varios casos salen de archivos reales con los que fallaba el editor antiguo:
claves fuera de cualquier sección, claves con comillas, [[tablas]] repetidas
(guardar dejaba todas las copias con el último valor), listas de varias
líneas, .cfg de Forge 1.12, BOM al principio...
"""
import unittest
from unittest import mock

from services.modpacks import config_formats as cf


def fields(filename, text):
    doc = cf.parse_document(filename, text)
    assert doc["error"] is None, doc["error"]
    return {(f["section"], f["key"]): f for s in doc["sections"] for f in s["fields"]}


def change(filename, text, section, key, value):
    field = fields(filename, text)[(section, key)]
    return cf.apply_changes(filename, text, {str(field["id"]): value})


TOML = '''top_level = 5
"quoted key" = "hola"
max-players = 10

[general]
\t#Enables the thing
\t#Default: true
\tenabled = true
\t#Range: 0 ~ 64
\tradius = 16 # en bloques
\t#Allowed Values: LOW, MEDIUM, HIGH
\tquality = "MEDIUM"
\tratio = 0.5
\tlist = [
\t  "a", # primero
\t  "b",
\t]
\tdate = 1979-05-27

[[entries]]
name = "uno"
[[entries]]
name = "dos"
'''


class TomlTests(unittest.TestCase):
    def test_fields_the_old_editor_missed(self):
        found = fields("mod-server.toml", TOML)
        self.assertEqual(found[("", "top_level")]["value"], "5")
        self.assertEqual(found[("", "quoted key")]["value"], "hola")
        self.assertEqual(found[("", "max-players")]["type"], "integer")
        self.assertEqual(found[("general", "list")]["value"], ["a", "b"])
        self.assertEqual(found[("entries[0]", "name")]["value"], "uno")
        self.assertEqual(found[("entries[1]", "name")]["value"], "dos")
        # Las fechas no se editan con el formulario (solo como texto).
        self.assertNotIn(("general", "date"), found)

    def test_metadata_from_comments(self):
        found = fields("mod-server.toml", TOML)
        enabled = found[("general", "enabled")]
        self.assertEqual((enabled["type"], enabled["desc"], enabled["default_value"]), ("boolean", "Enables the thing", "true"))
        self.assertFalse(enabled["modified"])
        radius = found[("general", "radius")]
        self.assertEqual((radius["range"]["min"], radius["range"]["max"]), (0, 64))
        self.assertIn("en bloques", radius["desc"])
        quality = found[("general", "quality")]
        self.assertEqual((quality["type"], quality["allowed"]), ("enum", ["LOW", "MEDIUM", "HIGH"]))

    def test_repeated_array_tables_are_independent(self):
        out = change("x.toml", TOML, "entries[0]", "name", "cambiado")
        self.assertIn('name = "cambiado"\n[[entries]]\nname = "dos"', out)

    def test_only_the_value_changes(self):
        out = change("x.toml", TOML, "general", "radius", "32")
        self.assertEqual(out, TOML.replace("radius = 16 # en bloques", "radius = 32 # en bloques"))
        out = change("x.toml", TOML, "general", "list", ["a", 'con "comillas"'])
        self.assertIn('list = ["a", "con \\"comillas\\""]\n\tdate', out)
        self.assertEqual(fields("x.toml", out)[("general", "list")]["value"], ["a", 'con "comillas"'])
        out = change("x.toml", TOML, "general", "ratio", "2")
        self.assertIn("ratio = 2.0", out)
        out = change("x.toml", TOML, "", "quoted key", "adiós")
        self.assertIn('"quoted key" = "adiós"', out)

    def test_invalid_values_are_refused(self):
        found = fields("x.toml", TOML)
        cases = [
            (("general", "radius"), "65", "entre 0 y 64"),
            (("general", "radius"), "abc", "número entero"),
            (("general", "enabled"), "si", "true o false"),
            (("general", "quality"), "ULTRA", "uno de"),
            (("general", "ratio"), "1,5", "un número"),
        ]
        for key, value, message in cases:
            with self.assertRaises(cf.ChangeError) as ctx:
                cf.apply_changes("x.toml", TOML, {str(found[key]["id"]): value})
            self.assertIn(message, ctx.exception.errors[0]["message"])

    def test_crlf_and_bom_are_kept(self):
        text = "﻿[a]\r\nb = 1\r\nc = true\r\n"
        out = change("x.toml", text, "a", "b", "2")
        self.assertEqual(out, "﻿[a]\r\nb = 2\r\nc = true\r\n")

    def test_works_without_tomllib(self):
        # Python 3.10 no trae tomllib: el formulario no puede depender de él.
        with mock.patch.object(cf, "tomllib", None):
            found = fields("x.toml", TOML)
            self.assertEqual(found[("general", "list")]["value"], ["a", "b"])
            self.assertFalse(cf.validate_change("x.toml", TOML, TOML + "roto = \n")["ok"])
            self.assertTrue(cf.validate_change("x.toml", TOML, TOML + "nuevo = 1\n")["ok"])


class ValidationTests(unittest.TestCase):
    def test_broken_result_is_refused_with_line(self):
        result = cf.validate_change("x.toml", "a = 1\n", "a = 1\nb = \n")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["line"], 2)
        result = cf.validate_change("x.json", '{"a": 1}', '{"a": 1,,}')
        self.assertFalse(result["ok"])

    def test_uses_the_strictest_check_the_original_passes(self):
        # Un .json con comentarios no se puede exigir como JSON estricto...
        with_comments = '{\n  // hola\n  "a": 1\n}'
        self.assertTrue(cf.validate_change("x.json", with_comments, with_comments.replace("1", "2"))["ok"])
        # ...pero sí que siga siendo JSON con comentarios.
        self.assertFalse(cf.validate_change("x.json", with_comments, with_comments + "}")["ok"])

    def test_file_already_broken_does_not_block(self):
        result = cf.validate_change("x.toml", "a = \n", "a = \nb = 2\n")
        self.assertEqual((result["ok"], result["checked"]), (True, False))

    def test_unknown_formats_are_not_checked(self):
        self.assertEqual(cf.validate_change("x.txt", "a", "{{{")["checked"], False)


class ForgeCfgTests(unittest.TestCase):
    TEXT = '''# Config
general {
    # The level.
    # Default: 1; Range: [-1 ~ 127]
    I:"Spawner Silk Level"=1
    B:enabled=true
    D:chance=0.5
    S:"name"=hola mundo
    L:"big"=9000000000

    S:items <
        minecraft:stone
        minecraft:dirt
     >
}
'''

    def test_fields(self):
        found = fields("mod.cfg", self.TEXT)
        level = found[("general", "Spawner Silk Level")]
        self.assertEqual((level["type"], level["default"], level["range"]["max"]), ("integer", "1", 127))
        self.assertEqual(found[("general", "name")]["value"], "hola mundo")
        self.assertEqual(found[("general", "big")]["type"], "integer")
        self.assertEqual(found[("general", "items")]["value"], ["minecraft:stone", "minecraft:dirt"])

    def test_edit_values_and_lists(self):
        out = change("mod.cfg", self.TEXT, "general", "enabled", "false")
        self.assertIn("B:enabled=false\n", out)
        out = change("mod.cfg", self.TEXT, "general", "items", ["minecraft:sand"])
        self.assertIn("S:items <\n        minecraft:sand\n    >\n}", out)
        self.assertTrue(cf.validate_change("mod.cfg", self.TEXT, out)["ok"])

    def test_unbalanced_braces_are_invalid(self):
        self.assertFalse(cf.validate_change("mod.cfg", self.TEXT, self.TEXT + "}\n")["ok"])


class JsonAndSnbtTests(unittest.TestCase):
    JSON5 = '''{
\t// Opciones generales.
\t"general": {
\t\t// Energía por tick.
\t\t"energy": 30,
\t\tratio: 1.0,
\t\t"names": ["a", "b"],
\t},
\t"list": [{"x": 1}, {"x": 2}]
}'''
    SNBT = '''# FTB config
{
\t# Default: false
\tenabled: false
\tadmin: {
\t\t# Range: 0 ~ 100
\t\tchance: 0.5d
\t\tcount: 10L
\t\titems: ["minecraft:stone"]
\t}
}
'''

    def test_json5(self):
        found = fields("mod.json5", self.JSON5)
        self.assertEqual(found[("general", "energy")]["desc"], "Energía por tick.")
        self.assertEqual(found[("general", "ratio")]["type"], "float")
        self.assertEqual(found[("list[1]", "x")]["value"], "2")
        out = change("mod.json5", self.JSON5, "list[1]", "x", "5")
        self.assertIn('{"x": 1}, {"x": 5}', out)
        out = change("mod.json5", self.JSON5, "general", "names", ["c"])
        self.assertIn('"names": ["c"],', out)

    def test_bom_json(self):
        text = '﻿{"a": true}'
        self.assertEqual(change("x.json", text, "", "a", "false"), '﻿{"a": false}')
        self.assertTrue(cf.validate_change("x.json", text, text)["ok"])

    def test_snbt_keeps_suffixes(self):
        found = fields("ftb.snbt", self.SNBT)
        self.assertEqual(found[("admin", "chance")]["range"]["max"], 100)
        out = change("ftb.snbt", self.SNBT, "admin", "chance", "2")
        self.assertIn("chance: 2.0d", out)
        out = change("ftb.snbt", self.SNBT, "admin", "count", "20")
        self.assertIn("count: 20L", out)
        out = change("ftb.snbt", self.SNBT, "", "enabled", "true")
        self.assertTrue(fields("ftb.snbt", out)[("", "enabled")]["modified"])
        self.assertTrue(cf.validate_change("ftb.snbt", self.SNBT, out)["ok"])


class KeyValueTests(unittest.TestCase):
    def test_properties(self):
        text = "# comentario\nmotd=Hola mundo\nmax=20\nflag=true\n"
        found = fields("x.properties", text)
        self.assertEqual(found[("", "motd")]["value"], "Hola mundo")
        out = change("x.properties", text, "", "max", "30")
        self.assertEqual(out, text.replace("max=20", "max=30"))
        with self.assertRaises(cf.ChangeError):
            cf.apply_changes("x.properties", text, {str(found[("", "motd")]["id"]): "dos\nlíneas"})

    def test_ini_with_jei_style_comments(self):
        text = "[appearance]\n\t# Valid Values: Any integer greater than or equal to 175\n\t# Default Value: 350\n\theight = 350\n"
        height = fields("jei.ini", text)[("appearance", "height")]
        self.assertEqual((height["range"]["min"], height["default"]), (175, "350"))
        with self.assertRaises(cf.ChangeError):
            cf.apply_changes("jei.ini", text, {str(height["id"]): "100"})


class DetectTests(unittest.TestCase):
    def test_formats(self):
        self.assertEqual(cf.detect_format("a.cfg", "B:x=true\n"), "forgecfg")
        self.assertEqual(cf.detect_format("a.cfg", '[s]\nx = "y"\n'), "toml")
        self.assertEqual(cf.detect_format("a.cfg", "[s]\nx = y z\n"), "ini")
        self.assertIsNone(cf.detect_format("a.yaml", "a: 1"))
        self.assertEqual(cf.parse_document("a.txt", "hola")["format"], None)

    def test_too_many_fields(self):
        text = "\n".join(f"k{i} = {i}" for i in range(cf.MAX_FORM_FIELDS + 1))
        doc = cf.parse_document("big.toml", text)
        self.assertTrue(doc["too_big"])
        self.assertEqual(doc["sections"], [])

    def test_stale_id_is_refused(self):
        with self.assertRaises(cf.ChangeError):
            cf.apply_changes("x.toml", "a = 1\n", {"7": "2"})
        # Con la clave: si el id ya es otro campo (el archivo cambió), no se toca.
        text = "b = 1\na = 1\n"
        with self.assertRaises(cf.ChangeError):
            cf.apply_changes("x.toml", text, {"0": {"value": "2", "section": "", "key": "a"}})
        self.assertEqual(cf.apply_changes("x.toml", text, {"1": {"value": "2", "section": "", "key": "a"}}),
                         "b = 1\na = 2\n")


if __name__ == "__main__":
    unittest.main()
