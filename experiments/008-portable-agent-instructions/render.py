"""Deterministic, offline renderer. Never publishes or calls connectors."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "protocol.json"
REPO = "https://github.com/dhk/computational-experiments"
SOURCE_PATH = "experiments/008-portable-agent-instructions/protocol.json"
ADAPTERS = {
    "google-docs": ("Google Doc", "Use the authorized Google Drive/Docs connector to open the document. If private access fails, ask the owner for authorized access or text; do not assume web fetch can read a private Doc."),
    "notion": ("Notion page", "Use the authorized Notion connector to retrieve the page and child blocks. Report missing page or block scope and ask the owner for text or authorized access."),
    "github": ("GitHub file", "Use the authorized GitHub connector or local checkout to read the file and its referenced revision. If inaccessible, request the file or authorized access."),
}
LINKS = {"policy_url":"Authoritative protocol", "bootstrap_url":"Bootstrap",
         "coordination_url":"Work coordination", "knowledge_url":"Knowledge/artifacts",
         "engineering_url":"Engineering delivery", "registry_url":"Private actor registry",
         "receipt_url":"Adoption/upgrade receipt"}

def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

def json_bytes(obj) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()

def validate_profile(profile):
    if not isinstance(profile, dict) or set(profile) != set(LINKS) | {"surface"}:
        raise ValueError("profile must contain exactly the documented fields")
    if profile["surface"] not in ADAPTERS:
        raise ValueError("unsupported deployment surface")
    for field in LINKS:
        value = profile[field]
        if not isinstance(value, str) or re.search(r"[\s<>|\x00-\x1f]", value):
            raise ValueError("locator must be a single HTTPS URL")
        p = urlsplit(value)
        if p.scheme != "https" or not p.hostname or p.username or p.password:
            raise ValueError("locator must be HTTPS without embedded credentials")
    if profile["policy_url"] == profile["bootstrap_url"]:
        raise ValueError("protocol and bootstrap must have distinct destinations")

def validate_policy(policy):
    if policy.get("schema_version") != 1 or not re.fullmatch(r"\d+\.\d+", policy.get("policy_version", "")):
        raise ValueError("unsupported schema or invalid policy version")
    versions = [tuple(map(int, row["version"].split("."))) for row in policy["changelog"]]
    if not versions or versions != sorted(set(versions)) or versions[-1] != tuple(map(int, policy["policy_version"].split("."))):
        raise ValueError("changelog must be ordered and end at current version")
    rules = policy["rules"]
    ids = [rule["id"] for rule in rules]
    if not rules or len(set(ids)) != len(ids) or not all(r["heading"] and r["text"] for r in rules):
        raise ValueError("missing, duplicate or empty rules")

def render(policy, profile, revision, *, source_hash, renderer_hash, profile_hash):
    validate_policy(policy)
    validate_profile(profile)
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("expected full Git commit SHA")
    if not all(re.fullmatch(r"[0-9a-f]{64}", h) for h in (source_hash, renderer_hash, profile_hash)):
        raise ValueError("expected SHA-256")
    kind, read = ADAPTERS[profile["surface"]]
    version = policy["policy_version"]
    origin = f"Policy v{version} | Git revision {revision} | Source SHA-256 {source_hash}\nGit source: {REPO}/blob/{revision}/{SOURCE_PATH}"
    links = "\n".join(f"- {label}: {profile[key]}" for key, label in LINKS.items())
    protocol = "\n\n".join([
        f"# {policy['title']} v{version}", origin,
        "## Deployment destinations\n" + links,
        "## Changelog\n" + "\n".join(f"- {v['version']}: {v['summary']}" for v in policy["changelog"]),
        *[f"## {r['heading']} [{r['id']}]\n{r['text']}" for r in policy["rules"]],
        "## Matrix format\n" + " | ".join(policy["connection_inventory_columns"]) + "\nStatuses: " + ", ".join(policy["connection_inventory_statuses"]),
        "## Provenance\nGenerated projection. Change policy through reviewed Git changes; use the private registry for live operational state. Do not edit this copy as independent policy."
    ]) + "\n"
    standing = (
        "# Standing rule: Cross-Agent Coordination\n\n"
        "Use the work coordinator for handoffs and continuity, the knowledge store for artifacts, and the engineering repository for delivery. "
        "Search existing tasks and deliverables, maintain one task per work item with persistent request UUID, artifact links, next actor/action and completion criteria. "
        "Record handoffs and verified workflow state. Preserve approval and confidentiality.\n\n"
        f"Coordination: {profile['coordination_url']}\nAuthoritative protocol ({kind}): {profile['policy_url']}\n\n"
        f"{read}\nAt session startup and before handoffs check the current authoritative protocol version against the last verified implementation, "
        "check your queues, adopt applicable authorized changes and report blockers. Do not rely on stale copies or leave handoffs solely in chat.\n"
    )
    bootstrap = (
        f"# Agent Bootstrap\n\n{origin}\n\nRead the authoritative protocol {kind}: {profile['policy_url']}\n\n{read}\n\n"
        "Identify yourself, assess your actual capabilities, self-register only within existing authorization or reuse your verified registration. "
        "Check incoming/claimed/outbound queues; persist durable working instructions where supported and verify readback. "
        "Compare versions and report blockers. Return an ADOPTED/PARTIAL/BLOCKED receipt and full connection matrix. "
        "Registration is not permission to execute unrelated work.\n\n## Destinations\n" + links + "\n"
    )
    enrollment = (
        "I'd like you to participate in my cross-agent knowledge-sharing and coordination model.\n\n"
        f"Read the onboarding {kind}: {profile['bootstrap_url']}\n\n{read}\n\n"
        "Follow its instructions, identify what is new to you, adopt and verify the current authorized protocol, "
        "and return your adoption receipt and full connection matrix. Discuss blockers; do not assume capabilities or expand permissions.\n"
    )
    files = {name: value.encode() for name, value in {
        "protocol.md": protocol, "bootstrap.md": bootstrap,
        "standing-instructions.md": standing, "enrollment-prompt.txt": enrollment}.items()}
    provenance = {"git_revision":revision, "source_repository":REPO, "source_path":SOURCE_PATH,
                  "source_sha256":source_hash,"renderer_sha256":renderer_hash,"profile_sha256":profile_hash}
    files["protocol-contract.json"] = json_bytes({"policy":policy,"deployment":profile,"provenance":provenance})
    files["manifest.json"] = json_bytes({"schema_version":1,"policy_version":version,"surface":profile["surface"],
        **provenance, "outputs":{name:sha(data) for name,data in sorted(files.items())},
        "publication_status":"local-render-only"})
    return files

def git_revision():
    def git(*args):
        return subprocess.check_output(["git","-C",str(ROOT),*args], text=True).strip()
    paths = [SOURCE.name, Path(__file__).name]
    git("ls-files","--error-unmatch",*paths)
    if git("status","--porcelain","--",*paths):
        raise ValueError("commit source and renderer before rendering")
    return git("rev-parse","HEAD")

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile",type=Path,required=True)
    parser.add_argument("--out",type=Path,required=True,help="new private output directory")
    parser.add_argument("--expect-version",help="refuse unexpected policy version")
    args = parser.parse_args()
    try:
        source, profile = SOURCE.read_bytes(), args.profile.read_bytes()
        policy = json.loads(source)
        if args.expect_version and policy["policy_version"] != args.expect_version:
            raise ValueError("unexpected policy version")
        revision = git_revision()
        # Verify exact bytes against HEAD; status alone can miss race/assume-unchanged.
        for path, data in ((SOURCE,source),(Path(__file__),Path(__file__).read_bytes())):
            rel = str(path.relative_to(ROOT))
            committed = subprocess.check_output(["git","-C",str(ROOT),"show",f"{revision}:./{rel}"])
            if committed != data:
                raise ValueError("source or renderer differs from committed bytes")
        files = render(policy,json.loads(profile),revision,source_hash=sha(source),
                       renderer_hash=sha(Path(__file__).read_bytes()),profile_hash=sha(profile))
        args.out.mkdir(mode=0o700,exist_ok=False)
        for name,data in files.items():
            with (args.out/name).open("xb") as f:
                f.write(data)
    except (ValueError,KeyError,OSError,subprocess.CalledProcessError) as exc:
        parser.exit(1,f"Render refused: {exc}\n")

if __name__ == "__main__":
    main()
