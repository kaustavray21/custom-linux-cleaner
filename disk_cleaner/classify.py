"""Classification rules.

Two separate questions are answered here:

1. ``file_category(name)`` - what *type* is a personal file (image, video, CSV...)?
2. ``detect_unit(...)`` - is a *folder* a "unit": something that should be treated
   as one item (a virtual env, a Python package, a compiler, a cache, an app's
   data...) instead of a pile of loose files?

Files that live inside a unit are never listed as personal files: a PDF inside
``site-packages/matplotlib`` belongs to the matplotlib library, not to "PDFs".
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

# --------------------------------------------------------------------------
# 1. File types
# --------------------------------------------------------------------------

CATEGORIES = [
    "images", "videos", "audio", "archives", "disk_images", "pdfs",
    "documents", "datasets", "models", "code", "other",
]

CATEGORY_LABELS = {
    "images": "Images",
    "videos": "Videos",
    "audio": "Audio",
    "archives": "Archives (tar, zip…)",
    "disk_images": "Disk images & installers",
    "pdfs": "PDFs",
    "documents": "Documents & slides",
    "datasets": "Datasets (CSV…)",
    "models": "AI model files",
    "code": "Code & notebooks",
    "other": "Other",
}

_EXT = {
    "images": "jpg jpeg jpe jfif png gif webp heic heif avif bmp tif tiff svg ico psd xcf "
              "raw cr2 cr3 nef arw dng orf rw2 raf",
    "videos": "mp4 mkv mov avi webm m4v flv wmv mpg mpeg 3gp ts mts m2ts vob ogv",
    "audio": "mp3 wav flac m4a aac ogg oga opus wma aiff alac mid midi",
    "archives": "tar gz tgz xz txz bz2 tbz tbz2 zst tzst zip 7z rar lz lzma lz4 cab z",
    "disk_images": "iso img qcow2 vdi vmdk vhd vhdx deb rpm appimage run snap flatpak dmg msi exe apk",
    "pdfs": "pdf",
    "documents": "doc docx odt rtf txt md rst tex ppt pptx odp key xls ods pages numbers epub mobi djvu",
    "datasets": "csv tsv parquet feather arrow h5 hdf5 hdf nc npy npz jsonl ndjson pkl pickle "
                "tfrecord sqlite sqlite3 db xlsx avro orc mat sav dta rds rdata rda faiss lance",
    "models": "safetensors gguf ggml ckpt pt pth onnx tflite pb keras mlmodel engine",
    "code": "py ipynb js mjs cjs ts tsx jsx c h cc cpp hpp cxx rs go java kt kts scala rb php "
            "sh bash zsh pl lua r jl swift m mm cs fs vb sql html htm css scss vue svelte dart",
}
EXT_TO_CATEGORY = {ext: cat for cat, exts in _EXT.items() for ext in exts.split()}

# Double extensions that should be read as one (archive.tar.gz -> "tar.gz").
_DOUBLE_EXT = {"tar.gz", "tar.xz", "tar.bz2", "tar.zst", "tar.lz4", "tar.lzma", "tar.z"}


def file_extension(name: str) -> str:
    """Lower-case extension without the dot; understands ``.tar.gz`` style names.

    Hidden files without another dot (``.bashrc``) have no extension.
    """
    lower = name.lower()
    if lower.startswith("."):
        lower = lower[1:]
        if "." not in lower:
            # ".RData" style: the whole name is a known extension.
            return lower if lower in EXT_TO_CATEGORY else ""
    if "." not in lower:
        return ""
    stem, ext = lower.rsplit(".", 1)
    if "." in stem:
        rest, ext2 = stem.rsplit(".", 1)
        if rest and f"{ext2}.{ext}" in _DOUBLE_EXT:
            return f"{ext2}.{ext}"
    return ext


def file_category(name: str) -> str:
    ext = file_extension(name)
    if "." in ext:  # tar.gz and friends
        return "archives"
    return EXT_TO_CATEGORY.get(ext, "other")


# --------------------------------------------------------------------------
# 2. Folder units
# --------------------------------------------------------------------------

# Unit kinds, in the order they appear in the "space by consumer" chart legend.
KINDS = {
    "user": "Your files",
    "system": "System software",
    "app_data": "Apps' data & settings",
    "cache": "Caches",
    "venv": "Python virtual envs",
    "conda_env": "Conda envs",
    "pylib": "Python libraries",
    "node_modules": "node_modules",
    "lang_lib": "Other libraries & SDKs",
    "toolchain": "Compilers & interpreters",
    "model": "AI models & datasets",
    "build": "Build output & bytecode",
    "git": "Git data",
    "logs": "Logs",
    "temp": "Temporary files",
    "trash": "Trash",
}

@dataclass(frozen=True)
class Unit:
    kind: str
    label: str
    sticky: bool = False
    detail: str = ""  # e.g. Python version, toolchain family


@dataclass(frozen=True)
class Resolved:
    owner_kind: str          # kind that this folder's space is attributed to
    owner_sticky: bool       # whether the owner blocks new units below it
    record: Unit | None      # unit to record for this folder (may be a nested pylib)
    starts_owner: bool       # True when this folder is the root of its owner unit


_CONDA_INSTALL_NAMES = {"miniconda", "miniconda2", "miniconda3", "anaconda", "anaconda2", "anaconda3",
                        "miniforge", "miniforge3", "mambaforge", "micromamba", ".conda"}
_BREW_TOOLCHAINS = re.compile(
    r"^(python(@[\d.]+)?|gcc(@\d+)?|llvm(@\d+)?|clang.*|node(@\d+)?|go(@[\d.]+)?|rust|rustup|openjdk(@\d+)?|"
    r"ruby(@[\d.]+)?|perl|lua(@[\d.]+)?|luajit|julia|r|php(@[\d.]+)?|ghc(@[\d.]+)?|deno|bun|kotlin|"
    r"scala|erlang|elixir|zig|nim|dotnet|swift|cmake|binutils|nasm)$"
)
_SYSTEM_TOP = {"usr", "opt", "var", "boot", "etc", "snap", "root", "bin", "sbin", "lib", "lib32",
               "lib64", "libx32", "srv", "cdrom", "lost+found"}
_HOME_CACHES = {".npm": "npm cache", ".pnpm-store": "pnpm store", ".yarn": "Yarn cache",
                ".nuget": "NuGet packages", ".expo": "Expo cache", ".ccache": "ccache",
                ".gradle": "Gradle", ".m2": "Maven repository", ".ivy2": "Ivy cache",
                ".sbt": "sbt cache", ".coursier": "Coursier cache", ".bundle": "Bundler cache",
                ".node-gyp": "node-gyp headers", ".electron": "Electron cache", ".cpan": "CPAN"}
_HOME_TOOLCHAINS = {".pyenv": "pyenv", ".rustup": "Rust (rustup)", ".cargo": "Cargo",
                    ".nvm": "Node (nvm)", ".sdkman": "SDKMAN", ".jdks": "JDKs", ".julia": "Julia",
                    ".ghcup": "Haskell (ghcup)", ".dotnet": "dotnet", ".bun": "Bun", ".deno": "Deno",
                    ".volta": "Volta", ".fnm": "fnm", ".rbenv": "rbenv", ".rvm": "RVM",
                    ".goenv": "goenv", ".asdf": "asdf", ".mamba": "mamba", ".pixi": "pixi",
                    "Android": "Android SDK", "flutter": "Flutter SDK", "sdk": "SDKs",
                    ".platformio": "PlatformIO", ".espressif": "ESP-IDF", ".arduino15": "Arduino"}
_HOME_LANG_LIBS = {".npm-global": "npm global packages", "R": "R libraries", ".gem": "Ruby gems",
                   ".cabal": "Cabal packages", ".stack": "Stack packages", ".opam": "opam",
                   ".pub-cache": "Dart/Flutter packages", ".composer": "Composer packages",
                   ".conan": "Conan packages", ".conan2": "Conan packages", ".vcpkg": "vcpkg"}
_HOME_MODELS = {".ollama": "Ollama", ".lmstudio": "LM Studio", ".keras": "Keras",
                ".insightface": "InsightFace", ".u2net": "rembg models", ".EasyOCR": "EasyOCR",
                ".deepface": "DeepFace", ".paddleocr": "PaddleOCR", ".gpt4all": "GPT4All",
                ".jan": "Jan", ".tabby": "Tabby"}
_CACHE_MODELS = {"huggingface": "Hugging Face", "torch": "PyTorch hub", "whisper": "Whisper",
                 "lm-studio": "LM Studio", "ollama": "Ollama", "kagglehub": "Kaggle hub",
                 "clip": "CLIP", "llama.cpp": "llama.cpp", "gpt4all": "GPT4All",
                 "sentence_transformers": "Sentence Transformers", "fastembed": "FastEmbed",
                 "chroma": "Chroma", "nltk_data": "NLTK", "pip-models": "models"}
_BUILD_DIRS = {"__pycache__": "Python bytecode", ".pytest_cache": "pytest cache",
               ".mypy_cache": "mypy cache", ".ruff_cache": "ruff cache", ".tox": "tox envs",
               ".nox": "nox envs", ".ipynb_checkpoints": "Notebook checkpoints",
               ".next": "Next.js build", ".nuxt": "Nuxt build", ".parcel-cache": "Parcel cache",
               ".turbo": "Turborepo cache", ".angular": "Angular cache", ".svelte-kit": "SvelteKit build",
               ".gradle": "Gradle project cache", ".dart_tool": "Dart tool cache", "__pypackages__": "PEP 582 packages"}
_PROJECT_MARKERS = {"setup.py", "pyproject.toml", "package.json", "Cargo.toml", "CMakeLists.txt",
                    "build.gradle", "build.gradle.kts", "pom.xml", "Makefile", "meson.build", "go.mod"}
_SITE_DIRS = {"site-packages", "dist-packages"}
_GENERIC_VENV_NAMES = {".venv", "venv", "env", ".env", "virtualenv", ".virtualenv", "pyenv"}
_GENERIC_PARENTS = {"bin", "src", "lib", "backend", "server", "app", "api", "python", "envs"}


def _pkg_name(dirname: str) -> str:
    """'numpy-1.26.4.dist-info' -> 'numpy'; 'PyYAML' -> 'pyyaml'."""
    base = dirname
    for suffix in (".dist-info", ".egg-info", ".egg"):
        if base.endswith(suffix):
            base = base[: -len(suffix)].split("-")[0]
            break
    return re.sub(r"[-_.]+", "_", base).lower()


def read_pyvenv_version(path: str) -> str:
    try:
        with open(os.path.join(path, "pyvenv.cfg"), encoding="utf-8", errors="replace") as fh:
            for line in fh:
                key, _, value = line.partition("=")
                if key.strip() in ("version", "version_info"):
                    return value.strip()
    except OSError:
        pass
    return ""


class Classifier:
    """Folder-unit detection. ``homes`` are the home folders whose layout we know."""

    def __init__(self, homes: list[str] | None = None):
        homes = homes if homes is not None else [os.path.expanduser("~")]
        self.homes = [h.rstrip("/") for h in homes if h]

    # -- helpers -----------------------------------------------------------
    def _home_rel(self, path: str) -> str | None:
        for home in self.homes:
            if path == home:
                return ""
            if path.startswith(home + "/"):
                return path[len(home) + 1:]
        return None

    # -- main rule set -----------------------------------------------------
    def detect(self, path: str, entries: set[str], parent_entries: set[str] | frozenset = frozenset(),
               parent_kind: str = "user") -> Unit | None:
        """Return the unit this folder starts, or None.

        ``entries`` are the names directly inside the folder, ``parent_entries``
        the names next to it, ``parent_kind`` the owner kind of the parent folder.
        """
        name = os.path.basename(path)
        parent = os.path.dirname(path)
        parent_name = os.path.basename(parent)

        # Environments are recognised by their markers anywhere.
        if "pyvenv.cfg" in entries:
            ver = read_pyvenv_version(path)
            project = name
            if name in _GENERIC_VENV_NAMES:
                # ".venv" / "venv" are named after the project folder they live in.
                p = parent
                while os.path.basename(p) in _GENERIC_PARENTS and os.path.dirname(p) != p:
                    p = os.path.dirname(p)
                project = os.path.basename(p) or name
            return Unit("venv", project, True, f"Python {ver}" if ver else "")
        if "conda-meta" in entries:
            if name in _CONDA_INSTALL_NAMES or "condabin" in entries:
                return Unit("toolchain", f"Conda ({name})", False, "conda")
            return Unit("conda_env", name, True, "conda env")

        # Python packages inside site-packages / dist-packages.
        if parent_name in _SITE_DIRS:
            if name == "__pycache__":
                return Unit("pylib", "(bytecode)", True, parent)
            return Unit("pylib", _pkg_name(name), True, parent)

        if name == "node_modules" and parent_kind != "node_modules":
            return Unit("node_modules", parent_name or "/", True)
        if name == ".git" and ("HEAD" in entries or "objects" in entries):
            return Unit("git", parent_name, True)
        if name in _BUILD_DIRS and not (name == ".gradle" and self._home_rel(path) == ".gradle"):
            return Unit("build", _BUILD_DIRS[name], True)
        if "CACHEDIR.TAG" in entries and parent_kind != "model" and name != "hub":
            return Unit("build" if parent_entries & _PROJECT_MARKERS else "cache",
                        f"{parent_name}/{name}", True)
        if name in ("build", "dist", "target", "cmake-build-debug", "cmake-build-release") \
                and parent_entries & _PROJECT_MARKERS:
            return Unit("build", f"{parent_name}/{name}", True)
        if name.startswith(".Trash-") or (name == "Trash" and parent_name == "share"):
            return Unit("trash", "Trash", True)

        rel = self._home_rel(path)
        if rel is not None:
            unit = self._home_rule(rel, name, parent_name, entries)
            if unit:
                return unit
        else:
            unit = self._system_rule(path, name, parent, parent_name)
            if unit:
                return unit

        # Inside a conda install: pkgs/ is a cache, envs/ hold conda envs (caught above).
        if parent_kind == "toolchain" and name == "pkgs" and parent_name in _CONDA_INSTALL_NAMES:
            return Unit("cache", "conda packages cache", False)
        return None

    def _home_rule(self, rel: str, name: str, parent_name: str, entries: set[str]) -> Unit | None:
        parts = rel.split("/") if rel else []
        depth = len(parts)
        if depth == 0:
            return None
        top = parts[0]

        if depth == 1:
            if top == ".cache":
                return Unit("cache", "~/.cache", False)
            if top in _HOME_MODELS:
                return Unit("model", _HOME_MODELS[top], False)
            if top in _HOME_TOOLCHAINS:
                return Unit("toolchain", _HOME_TOOLCHAINS[top], False)
            if top in _HOME_LANG_LIBS:
                return Unit("lang_lib", _HOME_LANG_LIBS[top], True)
            if top in _HOME_CACHES:
                return Unit("cache", _HOME_CACHES[top], False)
            if top == "go" and "pkg" in entries:
                return Unit("lang_lib", "Go modules & tools", True)
            if top == "snap":
                return Unit("app_data", "Snap apps' data", False)
            if top in (".local", ".config", ".var"):
                # Containers: their sub-folders become units of their own, but loose files
                # directly inside (e.g. ~/.config/background = the wallpaper) are app settings,
                # never "your files".
                return Unit("app_data", f"~/{top}", False)
            if top.startswith(".") and top not in (".ssh", ".gnupg"):
                return Unit("app_data", top, False)
            return None

        # depth >= 2
        if top == ".cache":
            if depth == 2:
                if name in _CACHE_MODELS:
                    return Unit("model", _CACHE_MODELS[name], False)
                return Unit("cache", name, False)
            if parts[1] == "huggingface" and parent_name in ("hub", "datasets") and (
                    name.startswith("models--") or name.startswith("datasets--") or name.startswith("spaces--")):
                kind, _, repo = name.partition("--")
                return Unit("model", repo.replace("--", "/"), True, kind.rstrip("s"))
            if parts[1] == "pypoetry" and parent_name == "virtualenvs":
                return None  # the venv inside is caught by pyvenv.cfg
            return None
        if top == ".local":
            if depth == 2 and name in ("bin", "state", "include"):
                return Unit("app_data", f".local/{name}", False)
            if depth == 3 and parts[1] == "share":
                if name == "uv":
                    return Unit("toolchain", "uv", False)
                if name in ("virtualenvs",):
                    return Unit("app_data", "pipenv virtualenvs", False)
                return Unit("app_data", name, False)
            if depth == 4 and parts[1:3] == ["share", "uv"] and name == "python":
                return Unit("toolchain", "uv Pythons", False)
            if depth == 5 and parts[1:4] == ["share", "uv", "python"]:
                return Unit("toolchain", f"Python {name} (uv)", False, "python")
            if depth == 3 and parts[1] == "lib" and name.startswith("python"):
                return None  # user site-packages: packages detected individually
            return None
        if top in (".config", ".var") and depth == 2:
            if top == ".var" and name == "app":
                return None
            return Unit("app_data", name, False)
        if top == ".var" and depth == 3 and parts[1] == "app":
            return Unit("app_data", name, False)
        if top == "snap" and depth == 2:
            return Unit("app_data", f"snap: {name}", False)
        if top == ".pyenv" and depth == 3 and parts[1] == "versions":
            return Unit("toolchain", f"Python {name} (pyenv)", False, "python")
        if top == ".rustup" and depth == 3 and parts[1] == "toolchains":
            return Unit("toolchain", f"Rust {name}", False, "rust")
        if top == ".cargo" and depth == 2 and name in ("registry", "git"):
            return Unit("lang_lib", f"Cargo {name}", True)
        if top == ".nvm" and depth == 4 and parts[1:3] == ["versions", "node"]:
            return Unit("toolchain", f"Node {name} (nvm)", False, "node")
        if top == ".sdkman" and depth == 4 and parts[1] == "candidates" and name != "current":
            return Unit("toolchain", f"{parts[2]} {name} (SDKMAN)", False, parts[2])
        if top == ".jdks" and depth == 2:
            return Unit("toolchain", f"JDK {name}", False, "java")
        if top == "sdk" and depth == 2 and name.startswith("go"):
            return Unit("toolchain", f"Go {name[2:]}", False, "go")
        if top == ".gradle" and depth == 2 and name in ("caches", "wrapper"):
            return Unit("cache", f"Gradle {name}", False)
        return None

    def _system_rule(self, path: str, name: str, parent: str, parent_name: str) -> Unit | None:
        if parent == "/":
            if name in ("tmp",):
                return Unit("temp", "/tmp", False)
            if name == "home" or name in ("mnt", "media"):
                return None
            if name == "snap":
                return Unit("system", "Snap", False)
            if name in _SYSTEM_TOP:
                return Unit("system", f"/{name}", False)
            return None
        if path == "/var/tmp":
            return Unit("temp", "/var/tmp", False)
        if path == "/var/log":
            return Unit("logs", "/var/log", False)
        if path == "/var/cache":
            return Unit("cache", "/var/cache", False)
        if path in ("/usr/share/ollama", "/var/lib/ollama"):
            return Unit("model", "Ollama (system service)", False)
        if path in ("/var/lib/docker", "/var/lib/containerd"):
            return Unit("system", "Docker", False)
        if path == "/var/lib/snapd":
            return Unit("system", "Snap", False)
        if path == "/var/lib/flatpak":
            return Unit("system", "Flatpak", False)
        if parent == "/usr/lib/jvm":
            return Unit("toolchain", f"Java {name}", False, "java")
        if parent in ("/usr/lib/gcc", "/usr/libexec/gcc"):
            return Unit("toolchain", f"GCC ({path})", False, "gcc")
        if parent in ("/usr/lib", "/usr/local/lib") and re.match(r"^python\d+\.\d+$", name):
            return Unit("toolchain", f"{name.capitalize()} ({parent})", False, "python")
        if parent == "/usr/lib" and name.startswith("llvm-"):
            return Unit("toolchain", f"LLVM {name[5:]}", False, "llvm")
        if path == "/usr/local/go":
            return Unit("toolchain", "Go (/usr/local/go)", False, "go")
        if parent == "/usr/local" and name.startswith("cuda"):
            return Unit("toolchain", f"CUDA {name[5:] or ''}".strip(), False, "cuda")
        if parent == "/usr/lib" and name in ("rustlib", "ghc", "R", "ruby", "node_modules"):
            return Unit("toolchain", f"{name} (/usr/lib)", False, name)
        if parent == "/opt":
            return Unit("system", f"/opt/{name}", False)
        if path == "/home/linuxbrew/.linuxbrew":
            return Unit("system", "Homebrew", False)
        if parent == "/home/linuxbrew/.linuxbrew/Cellar":
            if _BREW_TOOLCHAINS.match(name):
                return Unit("toolchain", f"{name} (Homebrew)", False, name.split("@")[0])
            return None
        return None

    # -- ownership ---------------------------------------------------------
    @staticmethod
    def resolve(parent_kind: str, parent_sticky: bool, unit: Unit | None) -> Resolved:
        """Decide who owns a folder, given its parent's owner and its own detection."""
        if parent_sticky:
            # Only Python packages may be recorded inside a sticky owner (venv, conda env).
            if unit is not None and unit.kind == "pylib" and parent_kind in ("venv", "conda_env"):
                return Resolved(parent_kind, True, unit, False)
            return Resolved(parent_kind, True, None, False)
        if unit is None:
            return Resolved(parent_kind, False, None, False)
        return Resolved(unit.kind, unit.sticky, unit, True)
