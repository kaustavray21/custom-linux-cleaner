import os
import tempfile
import unittest

from disk_cleaner.classify import Classifier, Unit, file_category, file_extension

HOME = "/home/tester"


class FileTypeTests(unittest.TestCase):
    def test_extensions(self):
        self.assertEqual(file_extension("photo.JPG"), "jpg")
        self.assertEqual(file_extension("backup.tar.gz"), "tar.gz")
        self.assertEqual(file_extension("a.b.c.TXT"), "txt")
        self.assertEqual(file_extension(".bashrc"), "")
        self.assertEqual(file_extension(".hidden.tar.xz"), "tar.xz")
        self.assertEqual(file_extension("Makefile"), "")
        self.assertEqual(file_extension("tar.gz"), "gz")
        self.assertEqual(file_extension(".RData"), "rdata")

    def test_categories(self):
        cases = {
            "holiday.jpeg": "images", "clip.mkv": "videos", "song.flac": "audio",
            "postman.tar.gz": "archives", "data.tar": "archives", "x.zip": "archives",
            "ubuntu.iso": "disk_images", "pkg.deb": "disk_images",
            "paper.pdf": "pdfs", "talk.pptx": "documents", "train.csv": "datasets",
            "table.parquet": "datasets", "model.safetensors": "models", "llama.gguf": "models",
            "main.py": "code", "notes.ipynb": "code", "weird.xyz": "other", "index.faiss": "datasets", ".RData": "datasets", "README": "other",
        }
        for name, cat in cases.items():
            with self.subTest(name=name):
                self.assertEqual(file_category(name), cat)


class UnitTests(unittest.TestCase):
    def setUp(self):
        self.c = Classifier([HOME])

    def kind(self, path, entries=(), parent_entries=(), parent_kind="user"):
        unit = self.c.detect(path, set(entries), set(parent_entries), parent_kind)
        return unit.kind if unit else None

    def test_venv_by_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            venv = os.path.join(tmp, "myproject", ".venv")
            os.makedirs(venv)
            with open(os.path.join(venv, "pyvenv.cfg"), "w") as fh:
                fh.write("home = /usr/bin\nversion = 3.12.3\n")
            unit = self.c.detect(venv, {"pyvenv.cfg", "lib", "bin"})
            self.assertEqual(unit.kind, "venv")
            self.assertEqual(unit.label, "myproject")
            self.assertEqual(unit.detail, "Python 3.12.3")
            self.assertTrue(unit.sticky)

    def test_conda(self):
        self.assertEqual(self.kind(f"{HOME}/miniconda3/envs/ml", {"conda-meta", "lib"}), "conda_env")
        self.assertEqual(self.kind(f"{HOME}/miniconda3", {"conda-meta", "condabin", "envs"}), "toolchain")
        self.assertEqual(self.kind(f"{HOME}/miniconda3/pkgs", parent_kind="toolchain"), "cache")

    def test_python_packages(self):
        sp = f"{HOME}/proj/.venv/lib/python3.12/site-packages"
        unit = self.c.detect(f"{sp}/numpy-1.26.4.dist-info", set())
        self.assertEqual((unit.kind, unit.label), ("pylib", "numpy"))
        unit = self.c.detect(f"{sp}/PyYAML", set())
        self.assertEqual(unit.label, "pyyaml")
        unit = self.c.detect("/usr/lib/python3/dist-packages/requests", set())
        self.assertEqual(unit.kind, "pylib")

    def test_project_folders(self):
        self.assertEqual(self.kind(f"{HOME}/web/node_modules"), "node_modules")
        self.assertIsNone(self.kind(f"{HOME}/web/node_modules/a/node_modules", parent_kind="node_modules"))
        self.assertEqual(self.kind(f"{HOME}/web/.git", {"HEAD", "objects"}), "git")
        self.assertEqual(self.kind(f"{HOME}/web/src/__pycache__"), "build")
        self.assertEqual(self.kind(f"{HOME}/rs/target", {"CACHEDIR.TAG"}, {"Cargo.toml"}), "build")
        self.assertEqual(self.kind(f"{HOME}/py/dist", (), {"pyproject.toml"}), "build")
        # A folder called "build" in a normal place is not a build folder.
        self.assertIsNone(self.kind(f"{HOME}/Documents/build"))

    def test_home_layout(self):
        self.assertEqual(self.kind(f"{HOME}/.cache"), "cache")
        self.assertEqual(self.kind(f"{HOME}/.cache/pip"), "cache")
        self.assertEqual(self.kind(f"{HOME}/.cache/huggingface"), "model")
        self.assertEqual(self.kind(f"{HOME}/.cache/huggingface/hub", {"CACHEDIR.TAG"}, parent_kind="model"), None)
        repo = self.c.detect(f"{HOME}/.cache/huggingface/hub/models--Qwen--Qwen2.5-0.5B-Instruct", set(),
                             parent_kind="model")
        self.assertEqual((repo.kind, repo.label, repo.detail), ("model", "Qwen/Qwen2.5-0.5B-Instruct", "model"))
        self.assertEqual(self.kind(f"{HOME}/.ollama"), "model")
        self.assertEqual(self.kind(f"{HOME}/.pyenv/versions/3.12.9"), "toolchain")
        self.assertEqual(self.kind(f"{HOME}/.rustup/toolchains/stable-x86_64"), "toolchain")
        self.assertEqual(self.kind(f"{HOME}/.jdks/openjdk-21"), "toolchain")
        self.assertEqual(self.kind(f"{HOME}/.npm"), "cache")
        self.assertEqual(self.kind(f"{HOME}/.npm-global"), "lang_lib")
        self.assertEqual(self.kind(f"{HOME}/R"), "lang_lib")
        self.assertEqual(self.kind(f"{HOME}/.config"), "app_data")  # loose files in it are app settings
        self.assertEqual(self.kind(f"{HOME}/.config/Code"), "app_data")
        self.assertEqual(self.kind(f"{HOME}/.vscode"), "app_data")
        self.assertEqual(self.kind(f"{HOME}/.local/share/Trash"), "trash")
        self.assertEqual(self.kind(f"{HOME}/.local/share/uv/python/cpython-3.12"), "toolchain")
        # Normal user folders are not units.
        for p in ("Documents", "Downloads", "VScode", "Videos/2024"):
            self.assertIsNone(self.kind(f"{HOME}/{p}"))

    def test_system_layout(self):
        self.assertEqual(self.kind("/usr"), "system")
        self.assertEqual(self.kind("/tmp"), "temp")
        self.assertEqual(self.kind("/var/log"), "logs")
        self.assertEqual(self.kind("/usr/lib/jvm/java-21-openjdk-amd64"), "toolchain")
        self.assertEqual(self.kind("/usr/lib/python3.13"), "toolchain")
        self.assertEqual(self.kind("/usr/lib/llvm-18"), "toolchain")
        self.assertEqual(self.kind("/usr/local/cuda-12.4"), "toolchain")
        self.assertEqual(self.kind("/home/linuxbrew/.linuxbrew/Cellar/python@3.13"), "toolchain")
        self.assertIsNone(self.kind("/home/linuxbrew/.linuxbrew/Cellar/jq"))
        self.assertEqual(self.kind("/usr/share/ollama"), "model")
        self.assertIsNone(self.kind("/home"))
        self.assertIsNone(self.kind("/mnt"))


class ResolveTests(unittest.TestCase):
    def test_sticky_owner_keeps_contents(self):
        r = Classifier.resolve("venv", True, Unit("node_modules", "x", True))
        self.assertEqual((r.owner_kind, r.record), ("venv", None))

    def test_packages_recorded_inside_venv(self):
        pkg = Unit("pylib", "torch", True)
        r = Classifier.resolve("venv", True, pkg)
        self.assertEqual((r.owner_kind, r.record, r.starts_owner), ("venv", pkg, False))

    def test_non_sticky_owner_can_be_refined(self):
        hf = Unit("model", "Hugging Face", False)
        r = Classifier.resolve("cache", False, hf)
        self.assertEqual((r.owner_kind, r.record, r.starts_owner), ("model", hf, True))

    def test_inherit(self):
        r = Classifier.resolve("app_data", False, None)
        self.assertEqual((r.owner_kind, r.record), ("app_data", None))


if __name__ == "__main__":
    unittest.main()
