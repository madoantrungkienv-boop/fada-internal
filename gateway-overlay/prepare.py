"""Apply the Fada overlay to a fresh copy of the exact exported Gateway."""
import argparse
from hashlib import file_digest
from pathlib import Path
from shutil import copyfile
import subprocess
from zipfile import ZipFile


SOURCE_DIGEST = '282196961fe55840cecfd27650e1390b86e28fc49ebe738c1149623c8b6d17e0'
ROOT = Path(__file__).resolve().parent
FILES = (
    'internal/providers/fada_personal_catalog.go',
    'migrations/000101_fada_personal_providers.up.sql',
    'migrations/000101_fada_personal_providers.down.sql',
    'internal/store/pg/fada_personal_providers.go',
    'internal/providerresolve/fada_personal.go',
    'internal/providerresolve/fada_personal_test.go',
    'internal/http/fada_personal.go',
    'internal/http/fada_personal_test.go',
    'internal/http/fada_work.go',
    'internal/http/fada_work_test.go',
)


def isolate_work_tasks(gateway):
    pg = gateway/'internal/store/pg'
    changes = {
        'teams_tasks.go': [('FROM team_tasks t\n',
                            "FROM (SELECT * FROM team_tasks WHERE NOT (metadata ? 'fada_work')) t\n", 1)],
        'teams_tasks_progress.go': [("WHERE t.team_id = tm.id AND tm.status = 'active'\n",
                                     "WHERE t.team_id = tm.id AND tm.status = 'active'\n"
                                     "\t\t   AND NOT (t.metadata ? 'fada_work')\n", 5)],
        'teams_tasks_embedding.go': [("WHERE embedding IS NULL AND status NOT IN ('cancelled')",
                                      "WHERE embedding IS NULL AND status NOT IN ('cancelled')\n"
                                      "\t\t\t   AND NOT (metadata ? 'fada_work')", 1)],
    }
    for filename, replacements in changes.items():
        path = pg/filename
        code = path.read_text(encoding='utf8')
        for original, replacement, count in replacements:
            if code.count(original) != count:
                raise SystemExit(f'Unexpected GoClaw team task query in {filename}')
            code = code.replace(original, replacement)
        path.write_text(code,encoding='utf8')


def wire_fada_work(gateway):
    cmd = gateway/'cmd/gateway.go'
    upload = gateway/'internal/http/skills_upload.go'
    edits = (
        (cmd, 'server.SetFadaPersonalHandler(httpapi.NewFadaPersonalHandler(owned, pgStores.APIKeys))',
         'handler := httpapi.NewFadaPersonalHandler(owned, pgStores.APIKeys)\n'
         '\t\t\thandler.ConfigureWork(pgStores.Agents, pgStores.Skills, pgStores.Sessions, skillsH)\n'
         '\t\t\tserver.SetFadaPersonalHandler(handler)'),
        (upload, '\tskill := store.SkillCreateParams{',
         '\tvisibility := "internal"\n'
         '\tif private, _ := r.Context().Value(fadaPrivateSkillKey{}).(bool); private {\n'
         '\t\tvisibility = "private"\n\t}\n'
         '\tskill := store.SkillCreateParams{'),
        (upload, 'Visibility:  "internal",', 'Visibility:  visibility,'),
    )
    for path, original, replacement in edits:
        code = path.read_text(encoding='utf8')
        if code.count(original) != 1:
            raise SystemExit(f'Unexpected GoClaw source in {path.name}')
        path.write_text(code.replace(original,replacement),encoding='utf8')


def prepare(archive, destination):
    with archive.open('rb') as source:
        if file_digest(source,'sha256').hexdigest() != SOURCE_DIGEST:
            raise SystemExit('Archive does not match the exported Gateway ed8578e')
    destination.mkdir()
    with ZipFile(archive) as source:
        source.extractall(destination)
    gateway=destination/'GoClaw-Gateway'
    patch=ROOT/'company-registry.patch'
    subprocess.run(['git','apply','--check',str(patch)],cwd=gateway,check=True)
    subprocess.run(['git','apply',str(patch)],cwd=gateway,check=True)
    isolate_work_tasks(gateway)
    wire_fada_work(gateway)
    for name, original, replacement in (
        ("openai_config.go", "type OpenAIProvider struct {",
         "type OpenAIProvider struct {\n\tfadaCloudCompatibility bool"),
        ("openai_endpoints.go", "func (p *OpenAIProvider) isOllamaEndpoint() bool {",
         "func (p *OpenAIProvider) isOllamaEndpoint() bool {\n\tif p.fadaCloudCompatibility {\n\t\treturn false\n\t}"),
    ):
        target = gateway / "internal/providers" / name
        code = target.read_text(encoding="utf8")
        if code.count(original) != 1:
            raise SystemExit(f"Unexpected GoClaw source in {name}")
        target.write_text(code.replace(original, replacement), encoding="utf8")
    for path in FILES:
        target=gateway/path
        with target.open('xb') as out:
            out.write((ROOT/path).read_bytes())
    return gateway


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path)
    parser.add_argument('destination',type=Path)
    args=parser.parse_args()
    print(prepare(args.archive.resolve(),args.destination.resolve()))
