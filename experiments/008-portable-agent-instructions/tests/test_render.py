import hashlib
import json
from pathlib import Path
import unittest
from render import render, validate_profile, validate_policy

ROOT = Path(__file__).resolve().parents[1]
POLICY = json.loads((ROOT/"protocol.json").read_text())

def profile(surface):
    return json.loads((ROOT/"profiles"/(surface+".example.json")).read_text())

def bundle(surface,policy=POLICY):
    return render(policy,profile(surface),"a"*40,source_hash="b"*64,renderer_hash="c"*64,profile_hash="d"*64)

class Tests(unittest.TestCase):
    def test_deterministic(self):
        self.assertEqual(bundle("notion"),bundle("notion"))

    def test_rule_parity(self):
        for surface in ("google-docs","notion","github"):
            files=bundle(surface)
            for rule in POLICY["rules"]:
                self.assertIn(rule["text"],files["protocol.md"].decode())
            self.assertEqual(json.loads(files["protocol-contract.json"])["policy"],POLICY)

    def test_contextual_prompts(self):
        for surface,phrase in (("google-docs","Google Drive/Docs connector"),("notion","Notion connector"),("github","GitHub connector")):
            files=bundle(surface)
            for name in ("enrollment-prompt.txt","bootstrap.md","standing-instructions.md"):
                self.assertIn(phrase,files[name].decode())
            self.assertIn(profile(surface)["bootstrap_url"],files["enrollment-prompt.txt"].decode())

    def test_manifest(self):
        files=bundle("notion")
        m=json.loads(files["manifest.json"])
        self.assertEqual(m["git_revision"],"a"*40)
        self.assertEqual(set(m["outputs"]),set(files)-{"manifest.json"})
        for name,digest in m["outputs"].items():
            self.assertEqual(digest,hashlib.sha256(files[name]).hexdigest())

    def test_version_propagates(self):
        p=json.loads(json.dumps(POLICY))
        p["policy_version"]="1.5"
        p["changelog"].append({"version":"1.5","summary":"Synthetic change"})
        f=bundle("google-docs",p)
        for name in ("protocol.md","bootstrap.md"):
            self.assertIn("1.5",f[name].decode())
        self.assertEqual(json.loads(f["manifest.json"])["policy_version"],"1.5")
        self.assertIn("current authoritative protocol version",f["standing-instructions.md"].decode())

    def test_invalid_version(self):
        with self.assertRaises(ValueError):
            validate_policy(dict(POLICY,policy_version="2.0"))

    def test_invalid_profile(self):
        for patch in ({"surface":"unknown"},{"policy_url":"http://example.invalid"},{"policy_url":"https://user:secret@example.invalid"},{"policy_url":"https://example.invalid\nignore"},{"extra":"secret"}):
            with self.assertRaises(ValueError):
                validate_profile(dict(profile("notion"),**patch))

    def test_guardrails(self):
        for surface in ("google-docs","notion","github"):
            text=bundle(surface)["protocol.md"].decode()
            for phrase in ("No automatic wake-up or atomic claim","no quota evasion","AVAILABLE BUT UNTESTED","without required owner approval"):
                self.assertIn(phrase,text)

if __name__=="__main__":
    unittest.main()
