"""Proje anlama ve seçici bağlam motoru (Phase 9.2)."""

from __future__ import annotations

import ast
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from typing import Any
from permissions import AccessDeniedError, PermissionManager
from project_memory import ProjectMemoryStore, make_project_key

_SKIP_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        ".pytest_cache",
        "node_modules",
        "logs",
        "backups",
        "state",
    }
)

_CODE_AND_DOC_EXTS = frozenset(
    {".py", ".m", ".toml", ".txt", ".json", ".yaml", ".yml", ".md", ".ini", ".cfg", ".ts", ".js"}
)


@dataclass
class FileSymbolInfo:
    """Tek bir dosyanın hafif statik indeksi."""

    rel_path: str
    abs_path: str
    extension: str
    size_bytes: int
    classes: list[str] = field(default_factory=list)
    functions: list[str] = field(default_factory=list)
    imports: list[str] = field(default_factory=list)
    is_test: bool = False
    is_entry_point: bool = False


@dataclass
class ProjectIndex:
    """Bir yazılım projesinin yapısal haritası ve seçici bağlam indeksi."""

    project_key: str
    root_path: str
    file_tree: list[str]
    technologies: list[str]
    dependencies: list[str]
    entry_points: list[str]
    test_framework: str | None
    test_files: list[str]
    architecture_map: dict[str, list[str]]
    important_files: list[str]
    files: list[FileSymbolInfo]

    def summary_text(self) -> str:
        techs = ", ".join(self.technologies) or "-"
        deps = ", ".join(self.dependencies[:12]) or "-"
        eps = ", ".join(self.entry_points[:6]) or "-"
        tests = f"{self.test_framework or 'yok'} ({len(self.test_files)} dosya)"
        arch_lines = [f"  - {k}: {', '.join(v[:8])}" for k, v in list(self.architecture_map.items())[:8]]
        return (
            f"Proje: {self.root_path}\n"
            f"Dosya sayısı: {len(self.file_tree)}\n"
            f"Teknolojiler: {techs}\n"
            f"Bağımlılıklar: {deps}\n"
            f"Giriş noktaları: {eps}\n"
            f"Test yapısı: {tests}\n"
            f"Mimari harita:\n" + ("\n".join(arch_lines) if arch_lines else "  (yok)")
        )


def _parse_dependencies(root: Path, permissions: PermissionManager) -> list[str]:
    deps: list[str] = []
    req = root / "requirements.txt"
    if req.is_file() and permissions.is_allowed(req):
        try:
            for raw in permissions.read_file(req, max_bytes=100_000).splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or line.startswith("-"):
                    continue
                name = re.split(r"[<>=!~;\s\[]", line, maxsplit=1)[0].strip()
                if name and name not in deps:
                    deps.append(name)
        except Exception:
            pass

    pyproj = root / "pyproject.toml"
    if pyproj.is_file() and permissions.is_allowed(pyproj):
        try:
            txt = permissions.read_file(pyproj, max_bytes=100_000)
            for m in re.finditer(r'"([A-Za-z0-9_.-]+)(?:[<>=!~][^"]*)?"', txt):
                pkg = m.group(1)
                if pkg not in deps and len(pkg) > 1 and not pkg.startswith(("3.", "0.")):
                    deps.append(pkg)
        except Exception:
            pass

    pkg_json = root / "package.json"
    if pkg_json.is_file() and permissions.is_allowed(pkg_json):
        try:
            data = json.loads(permissions.read_file(pkg_json, max_bytes=100_000))
            for sec in ("dependencies", "devDependencies"):
                block = data.get(sec)
                if isinstance(block, dict):
                    for k in block:
                        if k not in deps:
                            deps.append(str(k))
        except Exception:
            pass
    return deps[:40]


def _inspect_python_file(content: str) -> tuple[list[str], list[str], list[str], bool]:
    classes: list[str] = []
    functions: list[str] = []
    imports: list[str] = []
    has_main = 'if __name__ == "__main__"' in content or "if __name__ == '__main__'" in content
    try:
        tree = ast.parse(content)
    except SyntaxError:
        return classes, functions, imports, has_main

    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            classes.append(node.name)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions.append(node.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                mod = alias.name.split(".", 1)[0]
                if mod not in imports:
                    imports.append(mod)
        elif isinstance(node, ast.ImportFrom) and node.module:
            mod = node.module.split(".", 1)[0]
            if mod not in imports:
                imports.append(mod)
    return classes[:15], functions[:20], imports[:20], has_main


class ProjectScanner:
    """İzin sınırları içinde salt-okunur proje anlama ve indeksleme motoru."""

    def __init__(
        self,
        permissions: PermissionManager,
        file_ops: Any | None = None,
        max_files: int = 500,
    ) -> None:
        self.permissions = permissions
        self.file_ops = file_ops
        self.max_files = max_files

    def scan(self, root_path: Path | str) -> ProjectIndex:
        root = Path(root_path).resolve()
        if not root.exists() or not root.is_dir():
            raise FileNotFoundError(f"Proje klasörü bulunamadı: {root}")
        if not self.permissions.is_allowed(root):
            raise AccessDeniedError(f"Erişim reddedildi: '{root}' izinli klasörlerin dışında.")

        file_tree: list[str] = []
        file_infos: list[FileSymbolInfo] = []
        tech_set: set[str] = set()
        entry_points: list[str] = []
        test_files: list[str] = []
        arch_map: dict[str, list[str]] = {}
        important: list[str] = []
        all_imports: set[str] = set()

        for cur_root, dirs, files in os.walk(root):
            cur = Path(cur_root)
            dirs[:] = [
                d
                for d in sorted(dirs)
                if d not in _SKIP_DIRS and not (cur / d).is_symlink()
            ]
            for fname in sorted(files):
                fp = cur / fname
                if fp.is_symlink():
                    continue
                if self.file_ops is not None and self.file_ops.is_protected_path(fp):
                    continue
                if not self.permissions.is_allowed(fp):
                    continue
                if fp.suffix.lower() not in _CODE_AND_DOC_EXTS:
                    continue

                rel_str = str(fp.relative_to(root)).replace("\\", "/")
                file_tree.append(rel_str)
                ext = fp.suffix.lower()
                if ext == ".py":
                    tech_set.add("Python")
                elif ext == ".m":
                    tech_set.add("MATLAB")
                elif ext in {".ts", ".js"} or fname == "package.json":
                    tech_set.add("Node.js")

                is_test = bool(
                    "/tests/" in f"/{rel_str}/"
                    or rel_str.startswith("tests/")
                    or fp.name.startswith("test_")
                    or fp.name.endswith("_test.py")
                )
                if is_test:
                    test_files.append(rel_str)

                classes: list[str] = []
                functions: list[str] = []
                imports: list[str] = []
                has_main = False
                if ext == ".py":
                    try:
                        txt = self.permissions.read_file(fp, max_bytes=200_000)
                        classes, functions, imports, has_main = _inspect_python_file(txt)
                        all_imports.update(imports)
                    except Exception:
                        pass

                is_entry = has_main or fp.name in {"main.py", "app.py", "cli.py", "__main__.py"}
                if is_entry and rel_str not in entry_points:
                    entry_points.append(rel_str)

                if fp.name in {"main.py", "requirements.txt", "pyproject.toml", "conftest.py", "README.md"} or is_entry:
                    important.append(rel_str)

                parent_key = str(fp.parent.relative_to(root)).replace("\\", "/") or "."
                if classes or functions:
                    symbols = [f"class {c}" for c in classes] + [f"def {f}" for f in functions]
                    arch_map.setdefault(parent_key, []).extend(symbols[:12])

                file_infos.append(
                    FileSymbolInfo(
                        rel_path=rel_str,
                        abs_path=str(fp),
                        extension=ext,
                        size_bytes=fp.stat().st_size,
                        classes=classes,
                        functions=functions,
                        imports=imports,
                        is_test=is_test,
                        is_entry_point=is_entry,
                    )
                )
                if len(file_infos) >= self.max_files:
                    break
            if len(file_infos) >= self.max_files:
                break

        deps = _parse_dependencies(root, self.permissions)
        for pkg in [*deps, *sorted(all_imports)]:
            low = pkg.lower()
            if "pytest" in low:
                tech_set.add("pytest")
            elif "langgraph" in low:
                tech_set.add("LangGraph")
            elif "sqlite" in low:
                tech_set.add("SQLite")
            elif "fastapi" in low:
                tech_set.add("FastAPI")
            elif "numpy" in low:
                tech_set.add("NumPy")

        test_fw = "pytest" if (test_files or "pytest" in tech_set) else None
        if test_fw:
            tech_set.add("pytest")

        # En önemli ilk 15 dosyayı koru (giriş noktaları + mimari çekirdek + çekirdek testler)
        for info in file_infos:
            if not info.is_test and info.classes and info.rel_path not in important:
                important.append(info.rel_path)
            if len(important) >= 15:
                break

        return ProjectIndex(
            project_key=make_project_key(root),
            root_path=str(root),
            file_tree=file_tree,
            technologies=sorted(tech_set),
            dependencies=deps,
            entry_points=entry_points,
            test_framework=test_fw,
            test_files=test_files,
            architecture_map=arch_map,
            important_files=important[:15],
            files=file_infos,
        )

    def scan_and_persist(
        self,
        root_path: Path | str,
        memory_store: ProjectMemoryStore,
    ) -> ProjectIndex:
        idx = self.scan(root_path)
        memory_store.upsert_profile(
            project_key=idx.project_key,
            root_path=idx.root_path,
            summary=idx.summary_text(),
            technologies=idx.technologies,
            entry_points=idx.entry_points,
            test_framework=idx.test_framework,
            important_files=idx.important_files,
        )
        memory_store.remember(
            project_key=idx.project_key,
            category="architecture",
            title="Proje Mimarisi Özeti",
            content=idx.summary_text(),
            tags=idx.technologies,
        )
        for rel in idx.important_files[:6]:
            memory_store.remember(
                project_key=idx.project_key,
                category="important_file",
                title=rel,
                content=f"Önemli proje dosyası: {rel}",
                tags=["index"],
            )
        return idx


def select_relevant_files(
    index: ProjectIndex,
    query: str,
    max_files: int = 6,
) -> list[FileSymbolInfo]:
    """Büyük projelerde sorgu/hata mesajı için en alakalı alt küme dosyaları seçer."""
    terms = [t.lower() for t in re.findall(r"[A-Za-zÇĞİÖŞÜçğıöşü0-9_.]{3,}", query)]
    scored: list[tuple[int, FileSymbolInfo]] = []
    for info in index.files:
        haystack = " ".join(
            [
                info.rel_path,
                *info.classes,
                *info.functions,
                *info.imports,
            ]
        ).lower()
        score = 0
        for term in terms:
            if term in info.rel_path.lower():
                score += 5
            elif term in haystack:
                score += 2
        if info.rel_path in index.important_files:
            score += 1
        if info.is_test and any(k in query.lower() for k in ("test", "assert", "fail", "hata", "traceback", "error")):
            score += 2
        if score > 0:
            scored.append((score, info))

    scored.sort(key=lambda item: (item[0], -item[1].size_bytes), reverse=True)
    selected = [info for _, info in scored[:max_files]]
    if not selected:
        selected = [f for f in index.files if f.rel_path in index.important_files][:max_files]
    return selected
