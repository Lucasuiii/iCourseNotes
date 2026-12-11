"""Exercise the browser's real dispatch functions with offline fetch and Web Crypto."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest

from scripts.private_action_request import open_request


ROOT = Path(__file__).resolve().parents[1]
KEY = "offline-private-action-test-" * 2


@unittest.skipUnless(shutil.which("node"), "Node.js required for Web Crypto")
class FrontendWorkflowPrivacyTests(unittest.TestCase):
    def test_concurrent_requests_survive_reverse_consumption(self):
        script = r"""
const { webcrypto } = require("node:crypto");
const fs = require("node:fs");
const vm = require("node:vm");
const calls = [];
global.window = { crypto: webcrypto };
global.fetch = async (url, options) => {
  if (url.includes("/secrets/")) throw new Error("unexpected write to shared secret");
  if (options.method === "POST") {
    calls.push({ url, ...JSON.parse(options.body) });
    return { status: url.includes("delete_course.yml") ? 204 : 200 };
  }
  return { ok: true, json: async () => ({ state: "active" }) };
};
for (const filename of ["crypto.js", "github.js"]) {
  vm.runInThisContext(fs.readFileSync("frontend/js/" + filename, "utf8"));
}
global.ICS = window.ICS;
const github = ICS.github;
const target = ["Owner", "Repo", "main", "synthetic-pat"];
const key = process.argv[1];
Promise.all([
  github.triggerSingleRunWorkflow(...target, ["courseA"], true, key),
  github.triggerSingleRunWorkflow(...target, ["courseB"], false, key),
  github.triggerDeleteWorkflow(...target, ["courseC"], ["lessonC"], key),
  github.triggerExportWorkflow(...target, "courseD", "PDF", "lessonD", key)
]).then(() => process.stdout.write(JSON.stringify(calls))).catch(error => {
  console.error(error);
  process.exitCode = 1;
});
"""
        run = subprocess.run(
            ["node", "-e", script, KEY], cwd=ROOT, capture_output=True, text=True, check=True, timeout=30,
        )
        calls = json.loads(run.stdout)
        requests = []
        workflows = {"single_run": "single-run", "delete_course": "delete", "export": "export"}
        for call in reversed(calls):
            with self.subTest(call=call["url"]):
                inputs = call["inputs"]
                self.assertFalse({"course_id", "course_ids", "sub_ids"} & inputs.keys())
                workflow = call["url"].split("/")[-2].removesuffix(".yml")
                option = inputs.get("use_official_transcript", inputs.get("export_type", ""))
                body, _ = open_request(workflows[workflow], inputs["request_id"],
                                       inputs["request_ciphertext"], KEY, "owner/repo", option)
                requests.append(body)
                document = (ROOT / f".github/workflows/{workflow}.yml").read_text()
                self.assertIn("PRIVATE_ACTION_CIPHERTEXT: ${{ inputs.request_ciphertext }}", document)
                self.assertIn(f"scripts/private_action_request.py {workflows[workflow]}", document)
        self.assertCountEqual(requests, [
            {"COURSE_IDS": "courseA"}, {"COURSE_IDS": "courseB"},
            {"COURSE_IDS_INPUT": "courseC", "SUB_IDS_INPUT": "lessonC"},
            {"EXPORT_COURSE_ID": "courseD", "EXPORT_SUB_IDS": "lessonD"},
        ])
        first, second = (call["inputs"] for call in calls if "single_run.yml" in call["url"])
        with self.assertRaises(ValueError):
            open_request("single-run", first["request_id"], second["request_ciphertext"], KEY, "owner/repo", second["use_official_transcript"])
        with self.assertRaises(ValueError):
            open_request("delete", first["request_id"], first["request_ciphertext"], KEY, "owner/repo")
        with self.assertRaises(ValueError):
            open_request("single-run", first["request_id"], first["request_ciphertext"], KEY, "another/repo", first["use_official_transcript"])
