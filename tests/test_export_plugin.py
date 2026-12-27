"""Static packaging checks. No plugin code is executed."""
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
from hashlib import sha256
from unittest.mock import patch
import json
from pathlib import Path
import shlex
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"tools"))
import export_plugin as plugin


class ExportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.dest = self.root/"out"

    def run_export(self, sample="legend", **kw):
        args = dict(name="Test", profile="symbols-v1", allow=["graphics.draw"])
        return plugin.export(ROOT/"samples"/sample, self.dest, **{**args, **kw})

    def test_plan_is_static_and_predicts_export(self):
        for folder,profile,stem,ext in [
                ("samples/legend","symbols-v1","Legend",".luau"),
                ("samples/atlas-game","symbols-v1","Atlas",".lua"),
                ("examples/speedometer","hud-v1","Speed",".luau"),
                ("examples/settings","settings-v1","Trip",".lua")]:
            with self.subTest(package=folder):
                package = ROOT/folder
                target = self.root/stem
                args = dict(name=stem,profile=profile)
                with patch.object(plugin,"receipt",side_effect=AssertionError("unexpected grant")), \
                     patch.object(plugin,"write_new_directory",side_effect=AssertionError("unexpected output")):
                    info = plugin.plan(package,**args)
                self.assertEqual(info["script"],stem+ext)
                self.assertIsNone(info["vmUsedBytes"])
                self.assertTrue(info["fits"])
                self.assertEqual(info["overBytes"],0)
                self.assertEqual(info["remainingBytes"]+info["scriptBytes"],info["limitBytes"])
                declared = json.loads((package/"manifest.json").read_text())["permissions"]
                self.assertEqual(info["permissions"]["declared"],sorted(declared))
                built = plugin.export(package,target,allow=declared,**args)
                self.assertEqual(info["receiptRequired"],stem+ext+".grant" in built["files"])
                self.assertEqual(built["files"][stem+ext],
                                 dict(bytes=info["scriptBytes"],sha256=info["scriptSha256"]))

    def test_plan_requires_no_permissions_or_destination(self):
        args=[str(ROOT/"samples/legend"),"--profile","symbols-v1","--name","Legend","--plan"]
        for extra in (["--out",str(self.dest)],["--verify",str(self.dest)],["--allow","graphics.draw"]):
            with redirect_stderr(StringIO()),self.assertRaises(SystemExit) as failure:
                plugin.main(args+extra)
            self.assertEqual(failure.exception.code,2)
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(plugin.main(args),0)
        self.assertEqual(json.loads(output.getvalue())["action"],"plan")
        self.assertFalse(self.dest.exists())

    def test_oversize_plan_reports_exact_gap_and_cannot_export(self):
        folder = self.root/"mod"
        folder.mkdir()
        (folder/"manifest.json").write_text(json.dumps(dict(id="org.test.large",entry="main.lua",
            version="0.1.0",sdk="0.1.0",permissions=[],name="Large",author="SDK")))
        src=folder/"main.lua"
        src.write_text("--"+"x"*50000+"\n")
        args=[str(folder),"--profile","hud-v1","--name","Large"]
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(plugin.main(args+["--plan"]),1)
        result=json.loads(output.getvalue())
        self.assertFalse(result["fits"])
        self.assertGreater(result["overBytes"],0)
        self.assertEqual(result["remainingBytes"],0)
        self.assertEqual(result["scriptBytes"]-result["limitBytes"],result["overBytes"])
        with self.assertRaisesRegex(ValueError,"export limit"):
            plugin.export(folder,self.dest,name="Large",profile="hud-v1",allow=[])
        self.assertFalse(self.dest.exists())

    def test_quick_starts_use_one_profile_through_verification(self):
        # Parse published instructions as data. Never execute commands from docs.
        starts = [("docs/guides/create.md", "../HelloPanel", "hud-v1", "HelloPanel"),
                  ("docs/guides/export.md", "../Pad", "symbols-v1", "Pad")]
        for doc,package,profile,stem in starts:
            with self.subTest(doc=doc, package=package):
                commands = [shlex.split(line) for line in (ROOT/doc).read_text().splitlines()
                            if line.strip().startswith("python3 tools/") and package in line.split()]
                for args in commands:
                    self.assertIn("--profile", args)
                    self.assertEqual(args[args.index("--profile")+1],profile)
                exports = [args for args in commands if args[1]=="tools/export_plugin.py"]
                self.assertEqual(len(exports),3)
                for args,action in zip(exports,("--plan","--out","--verify")):
                    self.assertIn(action,args)
                    self.assertEqual(args[args.index("--name")+1],stem)
                    self.assertEqual(args.count("--allow"),int(action!="--plan"))
                    if action!="--plan":
                        self.assertEqual(args[args.index("--allow")+1],"graphics.draw")
                        self.assertEqual(args[args.index(action)+1],"../"+stem+"-export")

    def test_notice_follows_settings_header(self):
        plugin.export(ROOT/"examples/settings",self.dest,name="Trip",profile="symbols-v1",
                      allow=["storage.read","storage.write"])
        prefix = "-- LeonidaSDK Canvas v2\n-- Settings v1 org.example.settings\n"
        self.assertTrue((self.dest/"Trip.lua").read_text().startswith(prefix+plugin.SDK_NOTICE))

    def test_v071_first_run_store_is_separate_and_never_replaces_data(self):
        package = ROOT/"examples/settings"
        args = [str(package), "--profile", "symbols-v1", "--name", "SaveTest",
                "--init-settings-v071", str(self.dest)]
        with patch.object(plugin, "receipt", side_effect=AssertionError("unexpected grant")), \
                redirect_stdout(StringIO()) as output:
            self.assertEqual(plugin.main(args), 0)
        store = self.dest/"org.example.settings.bin"
        self.assertEqual(list(self.dest.iterdir()), [store])
        self.assertEqual(json.loads(output.getvalue())["destination"], "/data/leonida/config/lua4u/"+store.name)
        body = b"L4S1\x41\0\0\0\0\0\0\0\x14org.example.settings"
        self.assertEqual(store.read_bytes(), body + sha256(body).digest())
        store.write_bytes(b"saved state")
        with redirect_stderr(StringIO()):
            self.assertEqual(plugin.main(args), 1)
        self.assertEqual(store.read_bytes(), b"saved state")
        for flag, value in (("--allow", "storage.read"), ("--out", str(self.root/"plugin")),
                            ("--verify", str(self.root/"plugin"))):
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                plugin.main(args + [flag, value])

    def test_v071_first_run_store_checks_package_and_destination(self):
        args = dict(name="SaveTest", profile="symbols-v1")
        with self.assertRaisesRegex(ValueError, "does not request storage"):
            plugin.init_settings_v071(ROOT/"samples/legend", self.dest, **args)
        self.assertFalse(self.dest.exists())
        package = ROOT/"examples/settings"
        with self.assertRaisesRegex(ValueError, "outside the package"):
            plugin.init_settings_v071(package, package/"out", **args)
        self.dest.symlink_to(self.root/"missing", target_is_directory=True)
        with self.assertRaises(ValueError):
            plugin.init_settings_v071(package, self.dest, **args)
        self.assertFalse((self.root/"missing").exists())

    def test_v071_interrupted_output_can_be_retried_with_a_long_id(self):
        package = self.root/"mod"
        package.mkdir()
        identifier = "org.example." + "a"*116
        manifest = dict(id=identifier, name="Reader", author="SDK", version="0.1.0", sdk="0.1.0",
                        entry="main.luau", permissions=["storage.read"])
        (package/"manifest.json").write_text(json.dumps(manifest))
        (package/"main.luau").write_text('error("never run")\n')
        args = dict(name="Reader", profile="symbols-v1")
        original_open = Path.open

        def partial_write(path, *a, **kw):
            if path.suffix == ".bin":
                with original_open(path, "xb") as stream:
                    stream.write(b"L4")
                raise OSError("interrupted")
            return original_open(path, *a, **kw)

        with patch.object(Path, "open", partial_write), self.assertRaisesRegex(OSError, "interrupted"):
            plugin.init_settings_v071(package, self.dest, **args)
        self.assertEqual(list(self.root.iterdir()), [package])
        plugin.init_settings_v071(package, self.dest, **args)
        data = (self.dest/(identifier+".bin")).read_bytes()
        self.assertEqual(data[12], 128)
        self.assertEqual(data[13:-32], identifier.encode("ascii"))
        self.assertEqual(data[-32:], sha256(data[:-32]).digest())

    def test_exact_bytes_and_review(self):
        result = self.run_export()
        script = self.dest/"Test.luau"
        data = script.read_bytes()
        self.assertTrue(data.startswith(b"-- LeonidaSDK Canvas v2\n"))
        self.assertIn(b"L.Draw.button", data)
        self.assertNotIn(str(ROOT).encode(),data)
        mask = (1 << 5).to_bytes(4,"little")
        record = self.dest/"Test.luau.grant"
        self.assertEqual(record.read_bytes(), mask+sha256(mask+data).digest())
        self.assertEqual(result["files"], self.run_export(verify=True)["files"])
        with self.assertRaises(FileExistsError):
            self.run_export()
        for path in (script,record):
            saved = path.read_bytes()
            path.write_bytes(bytes(len(saved)))
            with self.assertRaises(ValueError):
                self.run_export(verify=True)
            path.write_bytes(saved)
        (self.dest/"unknown").touch()
        with self.assertRaises(ValueError):
            self.run_export(verify=True)

    def test_atlas_reproducible_across_permission_order(self):
        grants = ["player.read","graphics.draw","graphics.assets","world.read","input.read","blip.write"]
        a = self.run_export("atlas-game", allow=grants)
        b = self.run_export("atlas-game", allow=grants[::-1],verify=True)
        self.assertEqual(a["files"], b["files"])
        source = (self.dest/"Test.lua").read_text()
        self.assertIn("assets/dial.png",source)
        self.assertIn("N.SET_BLIP_SPRITE",source)
        self.assertNotIn("sim_world.lua",source)

    def test_no_implicit_access(self):
        for bad in ([],["graphics.draw"]*2,["graphics.draw","player.read"],["unknown"]):
            with self.assertRaises(ValueError):
                self.run_export(allow=bad)
        for name in ("../outside","NUL","abc.lua","", "a"*52):
            with self.assertRaises(ValueError):
                self.run_export(name=name)
        with self.assertRaises(ValueError):
            self.run_export(profile="pursuit-v1")
        self.assertFalse(self.dest.exists())

    def test_package_boundaries(self):
        folder = self.root/"mod"
        folder.mkdir()
        (folder/"manifest.json").write_text(json.dumps(dict(id="org.test.sample",entry="main.lua",
            version="0.1.0",sdk="0.1.0",permissions=[],name="Test",author="SDK")))
        (folder/"main.lua").write_text('local L = require("@leonida/sdk")\nerror("must never run")\n')
        args = dict(name="Test",allow=[],profile="hud-v1")
        with self.assertRaises(ValueError):
            plugin.export(folder,folder/"target",**args)
        plugin.export(folder,self.dest,**args)
        self.assertEqual([p.name for p in self.dest.iterdir()],["Test.lua"])
        self.assertIn("must never run",(self.dest/"Test.lua").read_text())
        other = self.root/"other"
        other.symlink_to(self.dest, target_is_directory=True)
        with self.assertRaises(ValueError):
            plugin.export(folder,other,verify=True,**args)

    def test_time_requires_distinct_review(self):
        self.assertNotEqual(plugin.receipt(b"x",["world.time"],[]),
                            plugin.receipt(b"x",["world.time"],["World.advance"]))
        with self.assertRaises(ValueError):
            plugin.receipt(b"x",["unknown"],[])


if __name__ == "__main__":
    unittest.main()
