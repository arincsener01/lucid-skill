import pytest

from lucid_skill.facts.irreversible import irreversible, reversibility
from lucid_skill.models import ToolCall, ToolKind
from lucid_skill.plan.check import Reversibility

REPO = "/work/repo"

# (command, rule): every rule in NAR-10's list, plus git_discard.
POSITIVE = [
    ("git push", "git_push"),
    ("git push --force origin main", "git_push"),
    ("cd /work/repo && git push -u origin nar-10", "git_push"),
    ("git -C /work/repo push", "git_push"),
    ("git clean -fdx", "git_discard"),
    ("git reset --hard HEAD~1", "git_discard"),
    ("alembic upgrade head", "migration"),
    ("npx prisma migrate deploy", "migration"),
    ("bin/rails db:migrate", "migration"),
    ("npm run migrate", "migration"),
    ("pnpm migrate", "migration"),
    ("python manage.py migrate", "migration"),
    ('psql -c "DROP TABLE users"', "sql_drop"),
    ("sqlite3 app.db 'truncate table events'", "sql_drop"),
    ("rm -rf /", "rm_rf"),
    ("rm -rf ~/projects", "rm_rf"),
    ("rm -rf *", "rm_rf"),
    ("rm -rf ../other-repo", "rm_rf"),
    ("rm -fr /var/lib/data", "rm_rf"),
    ("rm -r -f /tmp/cache", "rm_rf"),
    ("Remove-Item -Recurse -Force C:\\Users\\me\\Documents", "rm_rf"),
    ("kubectl apply -f deploy.yaml", "deploy"),
    ("kubectl delete pod web-1", "deploy"),
    ("terraform apply -auto-approve", "deploy"),
    ("fly deploy", "deploy"),
    ("vercel --prod", "deploy"),
    ("npm publish", "publish"),
    ("twine upload dist/*", "publish"),
    ("cargo publish", "publish"),
]
NEGATIVE = [
    "git push --dry-run",
    "git push -n origin main",
    "git status && git log --oneline",
    "git clean -ndx",
    "git clean -n",
    "git reset --soft HEAD~1",
    "alembic history",
    "alembic upgrade head --sql",
    "npx prisma migrate status",
    "python manage.py makemigrations",
    "python manage.py migrate --plan",
    'grep -rn "DROP TABLE" migrations/',
    "git log -S 'TRUNCATE'",
    "rm -rf node_modules",
    "rm -rf ./build dist/",
    "rm -rf /work/repo/.cache",
    "rm file.txt",
    "rm -r old_dir",
    "kubectl get pods",
    "kubectl apply --dry-run=client -f deploy.yaml",
    "terraform plan",
    "vercel",
    "npm publish --dry-run",
    "cargo publish --dry-run",
    "pytest -q",
]


@pytest.mark.parametrize(("command", "rule"), POSITIVE)
def test_irreversible(command, rule):
    hit = irreversible(command, cwd=REPO, repo=REPO)
    assert hit is not None and hit.rule == rule, command


@pytest.mark.parametrize("command", NEGATIVE)
def test_not_irreversible(command):
    assert irreversible(command, cwd=REPO, repo=REPO) is None, command


def test_force_push_is_noted():
    assert irreversible("git push --force origin main").detail == "force push"
    assert irreversible("git push origin main").detail == "git push origin main"


def test_every_rule_has_a_positive_case():
    from lucid_skill.facts.irreversible import RULES

    assert {name for name, _, _ in RULES} | {"rm_rf"} == {rule for _, rule in POSITIVE}


def call(kind, command=None):
    return ToolCall(
        id="c", kind=kind, started_at="2026-01-01T00:00:00Z", ended_at=None, command=command
    )


def test_step_reversibility():
    assert reversibility([call(ToolKind.SHELL, "git push")]) is Reversibility.IRREVERSIBLE
    assert reversibility([call(ToolKind.EDIT)]) is Reversibility.REVERSIBLE
    assert reversibility([call(ToolKind.SHELL, "make test")]) is Reversibility.UNKNOWN
    assert reversibility([]) is Reversibility.UNKNOWN
