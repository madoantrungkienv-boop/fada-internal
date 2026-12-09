"""Add the Fada work board to the pinned GoClaw source export."""

import argparse
import runpy
from pathlib import Path
from shutil import copyfile


def insert(path: Path, anchor: str, addition: str) -> None:
    content = path.read_bytes()
    newline = "\r\n" if b"\r\n" in content else "\n"
    marker = anchor.replace("\n", newline).encode("utf-8")
    if content.count(marker) != 1:
        raise ValueError(f"GoClaw source differs at {path}")
    path.write_bytes(content.replace(marker, addition.replace("\n", newline).encode("utf-8") + marker, 1))


def prepare(archive: Path, destination: Path) -> None:
    shared_overlay = Path(__file__).resolve().parent.parent / "gateway-overlay/prepare.py"
    gateway = runpy.run_path(str(shared_overlay))["prepare"](archive, destination)
    extension = Path(__file__).with_name("gateway")
    for path in extension.rglob("*"):
        if path.is_file():
            target = gateway / path.relative_to(extension)
            if target.exists():
                raise ValueError(f"GoClaw source already contains {target}")
            copyfile(path, target)
    server = gateway / "internal/gateway/server.go"
    insert(
        server,
        '\t// WebSocket endpoint',
        '\thttpapi.RegisterFadaWork(mux, s.sqlDB, s.tenantStore, s.apiKeyStore, s.fadaPersonalHandler)\n\n',
    )
    insert(
        server,
        '\tapiKeyStore ',
        '\tfadaPersonalHandler *httpapi.FadaPersonalHandler\n',
    )
    insert(
        server,
        '\ts.handlers = append(s.handlers, h)\n}\n\n// SetRuntimeLogsHandler',
        '\ts.fadaPersonalHandler = h\n',
    )
    web = destination / "GoClaw-Gateway/ui/web/src"
    insert(
        web / "components/providers/ws-provider.tsx",
        '          // Fetch tenant memberships asynchronously',
        '          if (client.tenantSlug === "fada" && !client.isOwner) {\n'
        '            localStorage.setItem(LOCAL_STORAGE_KEYS.TENANT_ID, client.tenantId);\n'
        '            store.setTenantSelected(true);\n'
        '          }\n',
    )
    module = web / "pages/fada-work"
    module.mkdir()
    for component in ("work-board.tsx", "task-ai.tsx"):
        copyfile(Path(__file__).with_name(component), module / component)
    routes = web / "routes.tsx"
    insert(
        routes,
        "const TeamsPage = lazyWithRetry(() =>",
        'const FadaWorkBoard = lazyWithRetry(() =>\n'
        '  import("@/pages/fada-work/work-board").then((m) => ({ default: m.FadaWorkBoard })),\n'
        ');\n',
    )
    insert(
        routes,
        '          <Route path={ROUTES.TEAMS} element={<TeamsPage key="list" />} />',
        '          <Route path="/fada/work" element={<FadaWorkBoard />} />\n',
    )
    insert(
        web / "components/layout/sidebar.tsx",
        "          <SidebarItem to={ROUTES.TEAMS}",
        '          <SidebarItem to="/fada/work" icon={ClipboardList} label="Công việc Fada" collapsed={collapsed} />\n',
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    prepare(args.archive, args.destination)
