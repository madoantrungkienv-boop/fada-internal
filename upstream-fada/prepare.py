"""Add the Fada work board to the pinned GoClaw source export."""

import argparse
from hashlib import file_digest
from pathlib import Path
from shutil import copyfile
from zipfile import ZipFile


ARCHIVE_SHA256 = "282196961fe55840cecfd27650e1390b86e28fc49ebe738c1149623c8b6d17e0"


def insert(path: Path, anchor: str, addition: str) -> None:
    content = path.read_bytes()
    marker = anchor.encode("utf-8")
    if content.count(marker) != 1:
        raise ValueError(f"GoClaw source differs at {path}")
    newline = "\r\n" if b"\r\n" in content else "\n"
    path.write_bytes(content.replace(marker, addition.replace("\n", newline).encode("utf-8") + marker, 1))


def prepare(archive: Path, destination: Path) -> None:
    with archive.open("rb") as source:
        if file_digest(source, "sha256").hexdigest() != ARCHIVE_SHA256:
            raise ValueError("Use the GoClaw Gateway ed8578e source export")
        source.seek(0)
        destination.mkdir()
        with ZipFile(source) as source_zip:
            source_zip.extractall(destination)

    web = destination / "GoClaw-Gateway/ui/web/src"
    module = web / "pages/fada-work"
    module.mkdir()
    copyfile(Path(__file__).with_name("work-board.tsx"), module / "work-board.tsx")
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
