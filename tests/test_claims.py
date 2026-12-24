"""What the skills tell Claude to do has to work."""
import os, shutil, subprocess, sys, tempfile, unittest
sys.path[:0] = [os.path.dirname(os.path.abspath(__file__))]
from test_crm import PY

SCRIPTS = os.path.dirname(PY)
SCHEMA = os.path.join(SCRIPTS, "..", "skills", "build", "starters", "quote-to-job.json")


class InitFromACopy(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def init(self):
        return subprocess.run([sys.executable, os.path.join(self.tmp, "s", "crm.py"), "init", "--dir", os.path.join(self.tmp, "crm"), "--schema", SCHEMA], capture_output=True, text=True, encoding="utf-8")

    def test_a_part_of_the_scripts_leaves_nothing_behind(self):
        os.mkdir(os.path.join(self.tmp, "s"))
        for f in ("crm.py", "crm_views.py"):
            shutil.copy(os.path.join(SCRIPTS, f), os.path.join(self.tmp, "s"))
        r = self.init()
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn("Copy the whole scripts folder", r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "crm")))

    def test_all_of_the_scripts_work(self):
        shutil.copytree(SCRIPTS, os.path.join(self.tmp, "s"))
        r = self.init()
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
