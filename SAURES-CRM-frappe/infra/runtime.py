"""Minimize the offline runtime of the pinned upstream image. No site access."""
from pathlib import Path
import shutil


def use_stdlib(framework):
    # Rebuild this local Framework variant with its own dependency declaration.
    # Do not edit installed dist-info, spoof an orjson module or change CRM.
    project = framework.parent / "pyproject.toml"
    text = project.read_text()
    for old, new in (('    "orjson~=3.11.5",\n', ''),
                     ('    "psycopg2-binary~=2.9.11",\n', ''),
                     ('"plutoprint~=0.23.0;', '"plutoprint==0.24.0;'),
                     ('"pypdf==6.21.4"', '"pypdf==7.4.2"')):
        if text.count(old) != 1:
            raise RuntimeError("Review updated Framework dependencies")
        text = text.replace(old, new)
    project.write_text(text)
    init = framework / "__init__.py"
    text = init.read_text()
    if text.count('__version__ = "16.67.1"') != 1:
        raise RuntimeError("Review updated Framework release")
    init.write_text(text.replace('__version__ = "16.67.1"', '__version__ = "16.67.1+saures.2"'))
    files = ("__init__.py", "app.py", "mcp/transport.py", "modules/import_file.py",
             "utils/data.py", "utils/response.py", "utils/__init__.py", "utils/safe_exec.py")
    for name in files:
        source = framework / name
        text = source.read_text()
        if text.count("\nimport orjson\n") != 1:
            raise RuntimeError(f"Review updated import in {name}")
        source.write_text(text.replace("\nimport orjson\n", "\nfrom frappe import saures_json as orjson\n"))
    queue = framework / "utils/telemetry/pulse/queue.py"
    text = queue.read_text()
    if text.count("from orjson import JSONDecodeError") != 1:
        raise RuntimeError("Review telemetry import")
    queue.write_text(text.replace("from orjson import JSONDecodeError", "from json import JSONDecodeError"))


def prune(bench):
    # These build trees are separate from crm/public and frappe/public.
    for project in ("crm/frontend", "frappe/flow", "frappe/island-toolchain", "frappe/studio/frontend"):
        shutil.rmtree(bench / "apps" / project / "node_modules")
    modules = bench / "apps/frappe/node_modules"
    # Static libraries loaded at runtime and the Socket.IO server must stay.
    for name in ("esbuild", "esbuild-linux-64", "esbuild-plugin-vue3", "launch-editor",
                 "loader-utils", "shell-quote", "postcss", "postcss-modules-local-by-default",
                 "postcss-modules-scope", "postcss-modules-sync", "@vue/component-compiler-utils",
                 "svgo", "cssnano", "autoprefixer", "sass", "rtlcss", "browserslist",
                 "source-map-js", "json5", "tmp", "brace-expansion", "minimatch", "picomatch",
                 "decode-uri-component", "domutils", "immutable",
                 # Both consumers now resolve the upstream root ws 8.23.1.
                 "socket.io-adapter/node_modules/ws", "engine.io-client/node_modules/ws"):
        shutil.rmtree(modules / name)
    for link in (modules / ".bin").iterdir():
        if link.is_symlink() and not link.exists():
            link.unlink()
    node = Path("/home/frappe/.nvm/versions/node/v24.24.0")
    for name in ("npm", "corepack", "yarn"):
        shutil.rmtree(node / "lib/node_modules" / name)
    for name in ("npm", "npx", "corepack", "pnpm", "pnpx", "yarn", "yarnpkg"):
        (node / "bin" / name).unlink()


if __name__ == "__main__":
    bench = Path("/home/frappe/frappe-bench")
    use_stdlib(bench / "apps/frappe/frappe")
    prune(bench)
