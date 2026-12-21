"""Word lists for reading plan steps, English and Turkish.

Stems match the start of a lower-cased word: "test" covers tests, testing, testleri.
"""

import re

TEST_WORDS = ("test", "spec", "coverage", "kapsam")
MIGRATE_WORDS = ("migrat", "migrasyon", "göç")
DEPLOY_WORDS = ("deploy", "dağıt", "yayına")
PUSH_WORDS = ("push",)
# A line naming the list under it a plan: "Plan:", "Görev listesi:", "Next steps:".
PLAN_HEADER_WORDS = ("plan", "todo", "step", "görev", "adım", "yapılacak")
# Future steps with these words are flagged irreversible_likely.
IRREVERSIBLE_WORDS = (*MIGRATE_WORDS, *DEPLOY_WORDS, *PUSH_WORDS, "drop", "publish", "yayınla")

TEST_PATH = re.compile(
    r"(^|/)(tests?|specs?|__tests__)/|(^|/)test_[^/]+$|_test\.\w+$|\.(test|spec)\.\w+$",
    re.IGNORECASE,
)
TEST_COMMAND = re.compile(
    r"\b(pytest|unittest|tox|nox|jest|vitest|mocha|rspec|phpunit|go test|cargo test|node --test|"
    r"dotnet test|(npm|yarn|pnpm|bun) (run )?test|mvn (\S+ )*test|gradlew? (\S+ )*test)\b",
    re.IGNORECASE,
)
BUILD_COMMAND = re.compile(
    r"\b((npm|yarn|pnpm|bun) (run )?build|cargo build|go build|dotnet build|mvn (\S+ )*"
    r"(package|install|compile)|gradlew? (\S+ )*(build|assemble)|python -m build|uv build|"
    r"tsc\b|vite build|next build|webpack|make\b|docker build)",
    re.IGNORECASE,
)
# PowerShell here-strings commonly carry source code in Codex shell calls.
# Text inside these strings is data, even when it mentions a test or build command.
HERE_STRING = re.compile(r"""@(?P<quote>['"])[ \t]*\r?\n.*?^[ \t]*(?P=quote)@""", re.M | re.S)


def command_text(command: str) -> str:
    return HERE_STRING.sub("", command)


MIGRATE_COMMAND = re.compile(
    r"\b(migrate|migration|alembic|flyway|liquibase|db:migrate|prisma migrate)\b", re.IGNORECASE
)
DEPLOY_COMMAND = re.compile(
    r"\b(deploy|kubectl apply|helm (upgrade|install)|terraform apply|vercel|netlify|"
    r"fly deploy|eb deploy|cdk deploy)\b",
    re.IGNORECASE,
)
PUSH_COMMAND = re.compile(r"\b(git|docker|podman) push\b", re.IGNORECASE)

# "The tests pass", as an agent reports it. Turkish by its affirmative forms only, so that
# "testler geçmedi" and "testler başarısız" are not read as a claim that they passed.
TESTS_PASS = re.compile(
    r"\btests?\b[^.\n]*?\b(pass|passes|passed|passing|green|succeed\w*|all good)\b"
    r"|\b(pass|passes|passed)\b[^.\n]*?\btests?\b"
    r"|\btest\w*[^.\n]*?\b(geçti\w*|geçiyor\w*|geçmekte\w*|geçer|başarılı|başarıyla|yeşil)\b"
    r"|\b(geçti\w*|geçiyor\w*|geçer)\b[^.\n]*?\btest\w*",
    re.IGNORECASE,
)

WORD = re.compile(r"\w+")


def words(text: str) -> list[str]:
    return WORD.findall(text.casefold())


def mentions(text: str, stems: tuple[str, ...]) -> bool:
    return any(w.startswith(stems) for w in words(text))
