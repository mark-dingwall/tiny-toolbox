"""Tests for prex. Run with `make test` (or python3 -m unittest discover -s tests).

Every fixture is created in a temporary folder, so this repo holds no .proschi files
and prex never lists its own tests.
"""
import http.client
import importlib.machinery
import importlib.util
import os
import subprocess
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
_loader = importlib.machinery.SourceFileLoader("prex", os.path.join(HERE, "..", "prex"))
_spec = importlib.util.spec_from_loader("prex", _loader)
prex = importlib.util.module_from_spec(_spec)
_loader.exec_module(prex)

HAVE_PROSCHI = prex.proschi_bin() is not None

GOOD = 'title "Shop" "A tiny shop"\nuser "User" [Browser]\napi "API" [REST API]\nuser -> api : HTTPS\nusecase "Buy" {\n  user -> api : POST /orders\n  api --> user : 201\n}\n'
BAD = 'title "Broken"\nuser "User" [Browser]\nuser -> nowhere : HTTPS\nusecase "Oops" {\n  user -> \n}\n'


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)
    return os.path.realpath(path)


def cfg_for(dirs, exclude_names=(".git", "node_modules"), exclude_paths=(), gitignore=True, viewer="/nonexistent"):
    return {"dirs": [os.path.realpath(d) for d in dirs], "exclude_names": set(exclude_names),
            "exclude_paths": [os.path.realpath(p) for p in exclude_paths], "gitignore": gitignore,
            "thumbnails": False, "viewer": viewer, "warnings": []}


class ConfigTests(unittest.TestCase):
    def test_parse_sections_and_comments(self):
        cfg, problems, seen = prex.parse_config("# c\n[dirs]\n~/a\n\n[exclude]\n.git\n~/a/b\n[options]\ngitignore = false\n")
        self.assertEqual(cfg["dirs"], ["~/a"])
        self.assertEqual(cfg["exclude"], [".git", "~/a/b"])
        self.assertEqual(cfg["options"], {"gitignore": "false"})
        self.assertEqual(problems, [])
        self.assertEqual(seen, {"dirs", "exclude", "options"})

    def test_parse_reports_problems(self):
        _, problems, _ = prex.parse_config("stray\n[nope]\n[options]\nno equals here\n")
        self.assertEqual(len(problems), 3)

    def test_missing_section_falls_back_with_warning(self):
        with tempfile.TemporaryDirectory() as t:
            conf = write(os.path.join(t, "config"), "[dirs]\n/tmp\n")
            old = prex.CONFIG
            prex.CONFIG = conf
            try:
                cfg = prex.load_config()
            finally:
                prex.CONFIG = old
            self.assertEqual(cfg["dirs"], [os.path.realpath("/tmp")])
            self.assertIn("node_modules", cfg["exclude_names"])  # from config.example
            self.assertTrue(any("[exclude]" in w for w in cfg["warnings"]))

    def test_first_run_creates_config(self):
        with tempfile.TemporaryDirectory() as t:
            old = prex.CONFIG
            prex.CONFIG = os.path.join(t, "sub", "config")
            try:
                prex.load_config()
                self.assertTrue(os.path.exists(prex.CONFIG))
            finally:
                prex.CONFIG = old


class ScanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.t = os.path.realpath(self.tmp.name)
        self.a = write(os.path.join(self.t, "repo", "docs", "a.proschi"), GOOD)
        self.spaced = write(os.path.join(self.t, "repo", "with space", "b c.proschi"), GOOD)
        write(os.path.join(self.t, "repo", "node_modules", "x.proschi"), GOOD)
        self.skipme = write(os.path.join(self.t, "repo", "skipme", "s.proschi"), GOOD)
        self.ign = write(os.path.join(self.t, "repo", "ignored", "i.proschi"), GOOD)
        write(os.path.join(self.t, "repo", ".gitignore"), "ignored/\n")
        subprocess.run(["git", "init", "-q", os.path.join(self.t, "repo")], check=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_name_path_and_gitignore_exclusions(self):
        cfg = cfg_for([self.t], exclude_paths=[os.path.join(self.t, "repo", "skipme")])
        files, skipped, _ = prex.scan(cfg)
        self.assertEqual(sorted(files), sorted([self.a, self.spaced]))
        self.assertEqual(skipped, 2)  # skipme + ignored; node_modules is a name exclusion

    def test_all_shows_everything(self):
        cfg = cfg_for([self.t], exclude_paths=[os.path.join(self.t, "repo", "skipme")])
        files, skipped, _ = prex.scan(cfg, show_all=True)
        self.assertEqual(len(files), 5)
        self.assertEqual(skipped, 0)

    def test_added_folder_bypasses_path_exclusion(self):
        skip = os.path.join(self.t, "repo", "skipme")
        cfg = cfg_for([self.t], exclude_paths=[skip])
        files, _, _ = prex.scan(cfg, added=[os.path.realpath(skip)])
        self.assertIn(self.skipme, files)

    def test_added_folder_keeps_exclusions_inside_it(self):
        skip = os.path.join(self.t, "repo", "skipme")
        cfg = cfg_for([self.t], exclude_paths=[skip])
        files, _, _ = prex.scan(cfg, added=[os.path.realpath(os.path.join(self.t, "repo"))])
        self.assertNotIn(self.skipme, files)
        files, _, _ = prex.scan(cfg, added=[os.path.realpath(self.t)])  # same as a configured folder
        self.assertNotIn(self.skipme, files)

    def test_relative_config_paths_are_ignored(self):
        with tempfile.TemporaryDirectory() as t:
            conf = write(os.path.join(t, "config"),
                         "[dirs]\nrelative/dir\n/tmp\n[exclude]\nsub/dir\n[options]\nviewer =\n")
            old = prex.CONFIG
            prex.CONFIG = conf
            try:
                cfg = prex.load_config()
            finally:
                prex.CONFIG = old
        self.assertEqual(cfg["dirs"], [os.path.realpath("/tmp")])
        self.assertEqual(cfg["exclude_paths"], [])
        self.assertTrue(cfg["viewer"].endswith("runtimes/proschi"))
        self.assertEqual(len(cfg["warnings"]), 3)

    def test_git_ignored_nothing_ignored_is_fine(self):
        self.assertEqual(prex.git_ignored([self.a]), set())


class DetailsTests(unittest.TestCase):
    def test_details(self):
        with tempfile.TemporaryDirectory() as t:
            p = write(os.path.join(t, "d.proschi"), GOOD + 'system ord "Ordering" {\n  from "x.proschi"\n}\n')
            d = prex.details(p)
        self.assertEqual(d["title"], "Shop")
        self.assertEqual(d["summary"], "A tiny shop")
        self.assertEqual(d["usecases"], ["Buy"])
        self.assertEqual(d["systems"], 1)
        self.assertEqual(d["nodes"], 2)


@unittest.skipUnless(HAVE_PROSCHI, "proschi CLI not found")
class ProschiTests(unittest.TestCase):
    def test_check_maps_paths_back(self):
        with tempfile.TemporaryDirectory() as t:
            good = write(os.path.join(t, "ok dir", "good.proschi"), GOOD)
            bad = write(os.path.join(t, "bad.proschi"), BAD)
            res = prex.check_all([good, bad])
        self.assertEqual(res[good][0], 0)
        self.assertGreater(res[bad][0] + res[bad][1], 0)

    def test_lz_matches_cli_share_link(self):
        with tempfile.TemporaryDirectory() as t:
            p = write(os.path.join(t, "s.proschi"), GOOD)
            out = prex.run_proschi(["share-link", "--base", "http://127.0.0.1:8766/app/", p]).stdout.strip()
        self.assertEqual(out.split("#code=")[1], prex.lz_uri(GOOD))

    def test_needed_files_follows_systems(self):
        with tempfile.TemporaryDirectory() as t:
            team = 'title "Team"\nsvc "Svc" [Service]\ncaller "Caller" [Service]\ncaller -> svc : call\nusecase "Do" {\n  caller -> svc : call\n  svc --> caller\n}\n'
            write(os.path.join(t, "teams", "team.proschi"), team)
            root = write(os.path.join(t, "org.proschi"),
                         'title "Org"\nuser "User" [Browser]\nsystem team "Team" {\n  from "teams/team.proschi"\n  expose svc "Svc" -> "Do"\n}\nuser -> team.svc : call\n')
            files = prex.needed_files(root)
        self.assertEqual(list(files), ["teams/team.proschi"])

    def test_needed_files_follows_nested_systems(self):
        with tempfile.TemporaryDirectory() as t:
            write(os.path.join(t, "a", "b", "leaf.proschi"),
                  'title "Leaf"\nx "X" [Service]\ny "Y" [Service]\ny -> x : c\nusecase "L" {\n  y -> x : c\n  x --> y\n}\n')
            write(os.path.join(t, "a", "mid.proschi"),
                  'title "Mid"\nz "Z" [Service]\nsystem leaf "Leaf" {\n  from "b/leaf.proschi"\n  expose x "X" -> "L"\n}\n'
                  'z -> leaf.x : c\nusecase "M" {\n  z -> leaf.x : c\n  leaf --> z\n}\n')
            root = write(os.path.join(t, "root.proschi"),
                         'title "Root"\nu "U" [Browser]\nsystem mid "Mid" {\n  from "a/mid.proschi"\n  expose z "Z" -> "M"\n}\nu -> mid.z : c\n')
            files = prex.needed_files(root)
        self.assertEqual(sorted(files), ["a/b/leaf.proschi", "a/mid.proschi"])


class ImportTests(unittest.TestCase):
    def test_needed_files_follows_imports(self):
        with tempfile.TemporaryDirectory() as t:
            write(os.path.join(t, "lib", "types.proschi"), 'import "more.proschi"\n')
            write(os.path.join(t, "lib", "more.proschi"), "# more\n")
            root = write(os.path.join(t, "main.proschi"), 'import "lib/types.proschi"\n' + GOOD)
            files = prex.needed_files(root)
        self.assertEqual(sorted(files), ["lib/more.proschi", "lib/types.proschi"])


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        t = os.path.realpath(cls.tmp.name)
        cls.scanned = os.path.join(t, "scanned")
        cls.other = os.path.join(t, "other")
        cls.inside = write(os.path.join(cls.scanned, "in.proschi"), GOOD)
        cls.outside = write(os.path.join(cls.other, "out.proschi"), GOOD)
        os.symlink(cls.outside, os.path.join(cls.scanned, "link.proschi"))
        cls.viewer = os.path.join(t, "viewer")
        write(os.path.join(cls.viewer, "app", "index.html"), "<p>viewer</p>")
        write(os.path.join(cls.viewer, "assets", "x.js"), "1")
        write(os.path.join(t, "secret.txt"), "secret")
        cls.cfg = cfg_for([cls.scanned], viewer=cls.viewer)
        cls._load = prex.load_config
        prex.load_config = lambda: cls.cfg
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), prex.Handler)
        cls.port = cls.httpd.server_address[1]
        cls._hosts = prex.ALLOWED_HOSTS
        prex.ALLOWED_HOSTS = {f"127.0.0.1:{cls.port}"}
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        prex.load_config = cls._load
        prex.ALLOWED_HOSTS = cls._hosts
        cls.tmp.cleanup()

    def get(self, path, host=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        c.request("GET", path, headers=dict({"Host": host or f"127.0.0.1:{self.port}"}, **(headers or {})))
        r = c.getresponse()
        body = r.read()
        c.close()
        return r.status, r.getheader("Location"), body

    def q(self, p):
        from urllib.parse import quote
        return quote(p)

    def test_health(self):
        self.assertEqual(self.get("/health")[0], 200)

    def test_foreign_host_refused(self):
        self.assertEqual(self.get("/health", host="evil.example:8766")[0], 403)

    def test_open_inside_redirects(self):
        status, loc, _ = self.get("/open?file=" + self.q(self.inside))
        self.assertEqual(status, 302)
        self.assertTrue(loc.startswith("/app/#code="))

    def test_open_outside_refused(self):
        self.assertEqual(self.get("/open?file=" + self.q(self.outside))[0], 403)
        self.assertEqual(self.get("/open?file=/etc/hosts")[0], 403)

    def test_symlink_escape_refused(self):
        self.assertEqual(self.get("/open?file=" + self.q(os.path.join(self.scanned, "link.proschi")))[0], 403)

    def test_add_is_per_request(self):
        self.assertEqual(self.get("/open?file=" + self.q(self.outside) + "&add=" + self.q(self.other))[0], 302)
        self.assertEqual(self.get("/open?file=" + self.q(self.outside))[0], 403)

    def test_cross_site_requests_ignore_add(self):
        q = "/open?file=" + self.q(self.outside) + "&add=" + self.q(self.other)
        self.assertEqual(self.get(q, headers={"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertEqual(self.get(q, headers={"Sec-Fetch-Site": "same-origin"})[0], 302)

    def test_static_serves_viewer_and_blocks_traversal(self):
        status, _, body = self.get("/app/")
        self.assertEqual((status, body), (200, b"<p>viewer</p>"))
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        c.request("GET", "/assets/x.js", headers={"Host": f"127.0.0.1:{self.port}"})
        r = c.getresponse()
        r.read()
        c.close()
        self.assertIn("javascript", r.getheader("Content-Type"))
        self.assertEqual(self.get("/%2e%2e/secret.txt")[0], 403)
        self.assertEqual(self.get("/../secret.txt")[0], 403)

    def test_missing_file_says_so(self):
        status, _, body = self.get("/open?file=" + self.q(os.path.join(self.scanned, "never.proschi")))
        self.assertEqual(status, 404)
        self.assertIn(b"moved or deleted", body)

    def test_cross_site_index_explains_ignored_folders(self):
        _, _, body = self.get("/?add=" + self.q(self.other), headers={"Sec-Fetch-Site": "cross-site"})
        self.assertIn(b"came from another site", body)

    def test_thumb_outside_refused(self):
        self.assertEqual(self.get("/thumb?file=" + self.q(self.outside))[0], 403)

    def test_deleted_file_gives_a_message(self):
        gone = write(os.path.join(self.scanned, "gone.proschi"), GOOD)
        orig = prex.viewer_link
        prex.viewer_link = lambda f: (os.remove(gone), orig(f))[1]  # deleted between check and read
        try:
            status, _, body = self.get("/open?file=" + self.q(gone))
        finally:
            prex.viewer_link = orig
        self.assertEqual(status, 404)
        self.assertIn(b"gone.proschi", body)

    def test_index_lists_and_escapes(self):
        write(os.path.join(self.scanned, "x.proschi"), 'title "<script>alert(1)</script>"\n')
        status, _, body = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn(b"&lt;script&gt;alert(1)&lt;/script&gt;", body)
        self.assertNotIn(b"<script>alert(1)", body)


if __name__ == "__main__":
    unittest.main()
